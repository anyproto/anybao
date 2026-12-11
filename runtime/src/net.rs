//! Outbound TCP for the host's HTTP clients: Happy Eyeballs (RFC 8305).
//!
//! ureq's own `TcpConnector` tries the resolved addresses one after
//! another in the resolver's order and splits the connect budget over
//! them geometrically: 1/2, 1/4, 1/8 … `generativelanguage.googleapis.com`
//! resolves to 8 AAAA and 8 A records, and a resolver that sorts IPv6
//! first hands the 8 IPv6 addresses 29.9 s of a 30 s budget. When the
//! IPv6 path drops packets — a router that changed its prefix while the
//! machine still sends from the old one, a VPN that routes IPv4 only —
//! every SYN goes unanswered, and IPv4 gets about 0.1 s for its 8 tries.
//! Browsers and curl race the families instead, so every other app on
//! the machine works while Bao reports `timed out (connect)`.
//!
//! [`agent`] builds a ureq agent whose TCP step races: the addresses
//! are put in alternate families, the first attempt starts at once,
//! and each next one starts [`ATTEMPT_DELAY`] later (or at once when
//! an attempt fails). The first socket that connects wins; the others
//! are closed when they finish. The connect budget is the one ureq
//! gives the step: the whole budget, for every attempt.

use std::io::{self, Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};

use ureq::unversioned::resolver::DefaultResolver;
use ureq::unversioned::transport::{
    Buffers, ConnectProxyConnector, ConnectionDetails, Connector, Either, LazyBuffers, NextTimeout,
    RustlsConnector, ShutdownHandle, Transport,
};
use ureq::{Error, Timeout};

/// RFC 8305 §5: the wait before the next connection attempt starts
/// while the earlier ones are still in flight.
pub const ATTEMPT_DELAY: Duration = Duration::from_millis(250);

/// A ureq agent with the racing TCP connector, the CONNECT proxy and
/// rustls of ureq's default chain, and its default resolver.
pub fn agent(config: ureq::config::Config) -> ureq::Agent {
    let connector =
        ().chain(ConnectProxyConnector::default())
            .chain(HappyEyeballs)
            .chain(RustlsConnector::default());
    ureq::Agent::with_parts(config, connector, DefaultResolver::default())
}

/// The racing TCP step of the connector chain, in place of ureq's
/// `TcpConnector`.
#[derive(Debug, Default)]
pub struct HappyEyeballs;

impl<In: Transport> Connector<In> for HappyEyeballs {
    type Out = Either<In, TcpTransport>;

    fn connect(
        &self,
        details: &ConnectionDetails,
        chained: Option<In>,
    ) -> Result<Option<Self::Out>, Error> {
        // a CONNECT proxy already opened the socket
        if let Some(transport) = chained {
            return Ok(Some(Either::A(transport)));
        }
        let budget = details.timeout.not_zero().map(|d| *d);
        let stream = race(&details.addrs, budget, ATTEMPT_DELAY, Arc::new(connect_one)).map_err(
            |e| match e {
                RaceError::Deadline => Error::Timeout(details.timeout.reason),
                RaceError::Failed(e) if is_timeout(&e) => Error::Timeout(Timeout::Connect),
                RaceError::Failed(e) => Error::Io(e),
            },
        )?;
        if details.config.no_delay() {
            stream.set_nodelay(true)?;
        }
        let config = details.config;
        let transport = TcpTransport::new(
            stream,
            LazyBuffers::new(config.input_buffer_size(), config.output_buffer_size()),
        );
        (details.register_shutdown)(transport.shutdown_handle())?;
        Ok(Some(Either::B(transport)))
    }
}

fn connect_one(addr: SocketAddr, budget: Option<Duration>) -> io::Result<TcpStream> {
    match budget {
        Some(t) => TcpStream::connect_timeout(&addr, t),
        None => TcpStream::connect(addr),
    }
}

fn is_timeout(e: &io::Error) -> bool {
    matches!(
        e.kind(),
        io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock
    )
}

/// Why no attempt connected.
#[derive(Debug)]
pub enum RaceError {
    /// The budget ran out while attempts were still in flight.
    Deadline,
    /// Every attempt ended; the last error.
    Failed(io::Error),
}

type ConnectFn<T> = Arc<dyn Fn(SocketAddr, Option<Duration>) -> io::Result<T> + Send + Sync>;

/// Race `connect` over `addrs` (RFC 8305 §5): alternate families, one
/// new attempt every `delay` or as soon as one fails, the first success
/// wins. `budget` bounds the whole race; `None` waits for ever.
///
/// An attempt still in flight when the race ends keeps its thread until
/// its own connect returns; its socket is then dropped, so it closes.
pub fn race<T: Send + 'static>(
    addrs: &[SocketAddr],
    budget: Option<Duration>,
    delay: Duration,
    connect: ConnectFn<T>,
) -> Result<T, RaceError> {
    let order = interleave(addrs);
    let deadline = budget.map(|b| Instant::now() + b);
    let (tx, rx) = mpsc::channel();
    let mut next = 0;
    let mut pending = 0;
    let mut last: Option<io::Error> = None;
    loop {
        let left = deadline.map(|d| d.saturating_duration_since(Instant::now()));
        if left == Some(Duration::ZERO) {
            return Err(RaceError::Deadline);
        }
        if let Some(&addr) = order.get(next) {
            next += 1;
            pending += 1;
            let tx = tx.clone();
            let connect = connect.clone();
            std::thread::Builder::new()
                .name(format!("connect {addr}"))
                .spawn(move || {
                    // a send to a finished race drops the socket: it closes
                    let _ = tx.send(connect(addr, left));
                })
                .map_err(RaceError::Failed)?;
        }
        if pending == 0 {
            return Err(RaceError::Failed(last.unwrap_or_else(|| {
                io::Error::new(io::ErrorKind::AddrNotAvailable, "no address to connect to")
            })));
        }
        // wait for a result, the next attempt's start, or the deadline
        let wait = match (next < order.len(), left) {
            (true, Some(left)) => Some(delay.min(left)),
            (true, None) => Some(delay),
            (false, left) => left,
        };
        let got = match wait {
            Some(wait) => match rx.recv_timeout(wait) {
                Ok(got) => Some(got),
                Err(mpsc::RecvTimeoutError::Timeout) => None,
                Err(mpsc::RecvTimeoutError::Disconnected) => unreachable!("tx is held"),
            },
            None => Some(rx.recv().expect("tx is held")),
        };
        match got {
            Some(Ok(stream)) => return Ok(stream),
            Some(Err(e)) => {
                pending -= 1;
                tracing::debug!(error = %e, "connect attempt failed");
                last = Some(e);
            }
            // the delay passed: the loop starts the next attempt
            None => {}
        }
    }
}

/// RFC 8305 §4: the resolver's order within each family, the families
/// alternating, the first family of the list first.
pub fn interleave(addrs: &[SocketAddr]) -> Vec<SocketAddr> {
    let Some(first) = addrs.first() else {
        return Vec::new();
    };
    let (mut lead, mut other): (Vec<_>, Vec<_>) =
        addrs.iter().partition(|a| a.is_ipv6() == first.is_ipv6());
    let mut out = Vec::with_capacity(addrs.len());
    let (mut lead, mut other) = (lead.drain(..), other.drain(..));
    loop {
        match (lead.next(), other.next()) {
            (None, None) => return out,
            (a, b) => out.extend(a.into_iter().chain(b).copied()),
        }
    }
}

/// A plain TCP transport: ureq's own is not public, so this one carries
/// the same behaviour — write all, one read per call, the timeouts set
/// on the socket only when they change.
pub struct TcpTransport {
    stream: Arc<Socket>,
    buffers: LazyBuffers,
    timeout_read: Option<Duration>,
    timeout_write: Option<Duration>,
}

/// The socket, shared (weakly) with the agent so that
/// `Agent::shutdown` can interrupt I/O blocked on it.
struct Socket(TcpStream);

impl ShutdownHandle for Socket {
    fn shutdown(&self) {
        // an error means the socket is already closed
        let _ = self.0.shutdown(std::net::Shutdown::Both);
    }
}

impl TcpTransport {
    fn new(stream: TcpStream, buffers: LazyBuffers) -> Self {
        Self {
            stream: Arc::new(Socket(stream)),
            buffers,
            timeout_read: None,
            timeout_write: None,
        }
    }

    fn shutdown_handle(&self) -> std::sync::Weak<dyn ShutdownHandle> {
        Arc::downgrade(&self.stream) as std::sync::Weak<dyn ShutdownHandle>
    }
}

/// `ureq`'s timeout check: a spent budget is a timeout, not a zero-length
/// socket timeout (which the OS refuses).
fn check(timeout: NextTimeout) -> Result<NextTimeout, Error> {
    if timeout.after.is_zero() {
        Err(Error::Timeout(timeout.reason))
    } else {
        Ok(timeout)
    }
}

fn set_timeout(
    timeout: NextTimeout,
    previous: &mut Option<Duration>,
    stream: &TcpStream,
    set: impl Fn(&TcpStream, Option<Duration>) -> io::Result<()>,
) -> io::Result<()> {
    let wanted = timeout.not_zero().map(|d| *d);
    if wanted != *previous {
        match set(stream, wanted) {
            Ok(()) => *previous = wanted,
            // macOS can refuse a timeout change after the peer closed with
            // unread request data; the read reports the outcome instead
            Err(e) if cfg!(target_os = "macos") && e.kind() == io::ErrorKind::InvalidInput => {}
            Err(e) => return Err(e),
        }
    }
    Ok(())
}

fn io_error(e: io::Error, reason: Timeout) -> Error {
    if is_timeout(&e) {
        Error::Timeout(reason)
    } else {
        Error::Io(e)
    }
}

impl Transport for TcpTransport {
    fn buffers(&mut self) -> &mut dyn Buffers {
        &mut self.buffers
    }

    fn transmit_output(&mut self, amount: usize, timeout: NextTimeout) -> Result<(), Error> {
        let timeout = check(timeout.for_write())?;
        set_timeout(
            timeout,
            &mut self.timeout_write,
            &self.stream.0,
            TcpStream::set_write_timeout,
        )?;
        let output = &self.buffers.output()[..amount];
        (&self.stream.0)
            .write_all(output)
            .map_err(|e| io_error(e, timeout.reason))
    }

    fn await_input(&mut self, timeout: NextTimeout) -> Result<bool, Error> {
        let timeout = check(timeout.for_read())?;
        set_timeout(
            timeout,
            &mut self.timeout_read,
            &self.stream.0,
            TcpStream::set_read_timeout,
        )?;
        let input = self.buffers.input_append_buf();
        let amount = loop {
            match (&self.stream.0).read(input) {
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                r => break r.map_err(|e| io_error(e, timeout.reason))?,
            }
        };
        self.buffers.input_appended(amount);
        Ok(amount > 0)
    }

    fn is_open(&mut self) -> bool {
        // a pooled socket is open when a non-blocking read would block:
        // bytes or an EOF there mean the server is done with it
        let stream = &self.stream.0;
        if stream.set_nonblocking(true).is_err() {
            return false;
        }
        let open = matches!(
            (&*stream).read(&mut [0]),
            Err(e) if e.kind() == io::ErrorKind::WouldBlock
        );
        open && stream.set_nonblocking(false).is_ok()
    }
}

impl std::fmt::Debug for TcpTransport {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("TcpTransport")
            .field("addr", &self.stream.0.peer_addr().ok())
            .finish()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::{Ipv4Addr, Ipv6Addr, TcpListener};
    use std::sync::Mutex;

    fn v6(n: u16) -> SocketAddr {
        SocketAddr::from((Ipv6Addr::new(0x2001, 0xdb8, 0, 0, 0, 0, 0, n), 443))
    }
    fn v4(n: u8) -> SocketAddr {
        SocketAddr::from((Ipv4Addr::new(192, 0, 2, n), 443))
    }

    #[test]
    fn interleave_alternates_families_from_the_first() {
        let got = interleave(&[v6(1), v6(2), v6(3), v4(1), v4(2)]);
        assert_eq!(got, vec![v6(1), v4(1), v6(2), v4(2), v6(3)]);
        let got = interleave(&[v4(1), v6(1), v6(2)]);
        assert_eq!(got, vec![v4(1), v6(1), v6(2)]);
        assert!(interleave(&[]).is_empty());
    }

    /// A scripted connect: each address sleeps, then succeeds or fails.
    fn scripted(
        plan: Vec<(SocketAddr, Duration, bool)>,
        log: Arc<Mutex<Vec<SocketAddr>>>,
    ) -> ConnectFn<SocketAddr> {
        Arc::new(move |addr, _budget| {
            log.lock().unwrap().push(addr);
            let (_, wait, ok) = *plan.iter().find(|p| p.0 == addr).unwrap();
            std::thread::sleep(wait);
            if ok {
                Ok(addr)
            } else if wait > Duration::from_millis(50) {
                Err(io::ErrorKind::TimedOut.into())
            } else {
                Err(io::ErrorKind::NetworkUnreachable.into())
            }
        })
    }

    /// The 10 Dec case: the IPv6 SYN gets no answer, IPv4 works. The
    /// race connects over IPv4 one attempt delay after the start, not
    /// after the IPv6 attempt's share of the budget.
    #[test]
    fn dead_ipv6_path_connects_over_ipv4_after_one_delay() {
        let log = Arc::new(Mutex::new(Vec::new()));
        let connect = scripted(
            vec![
                (v6(1), Duration::from_secs(5), false),
                (v4(1), Duration::from_millis(10), true),
            ],
            log.clone(),
        );
        let start = Instant::now();
        let got = race(
            &[v6(1), v4(1)],
            Some(Duration::from_secs(30)),
            Duration::from_millis(100),
            connect,
        )
        .unwrap();
        assert_eq!(got, v4(1));
        assert!(
            start.elapsed() < Duration::from_secs(1),
            "{:?}",
            start.elapsed()
        );
        assert_eq!(*log.lock().unwrap(), vec![v6(1), v4(1)]);
    }

    #[test]
    fn a_fast_failure_starts_the_next_attempt_at_once() {
        let log = Arc::new(Mutex::new(Vec::new()));
        let connect = scripted(
            vec![
                (v6(1), Duration::ZERO, false),
                (v4(1), Duration::ZERO, true),
            ],
            log,
        );
        let start = Instant::now();
        let got = race(
            &[v6(1), v4(1)],
            Some(Duration::from_secs(30)),
            Duration::from_secs(5),
            connect,
        )
        .unwrap();
        assert_eq!(got, v4(1));
        assert!(start.elapsed() < Duration::from_secs(1));
    }

    #[test]
    fn the_first_family_wins_when_it_answers_within_the_delay() {
        let log = Arc::new(Mutex::new(Vec::new()));
        let connect = scripted(
            vec![
                (v6(1), Duration::from_millis(10), true),
                (v4(1), Duration::from_millis(10), true),
            ],
            log.clone(),
        );
        let got = race(
            &[v6(1), v4(1)],
            Some(Duration::from_secs(30)),
            Duration::from_millis(500),
            connect,
        )
        .unwrap();
        assert_eq!(got, v6(1));
        assert_eq!(*log.lock().unwrap(), vec![v6(1)]);
    }

    #[test]
    fn every_path_dead_is_a_deadline() {
        let log = Arc::new(Mutex::new(Vec::new()));
        let connect = scripted(
            vec![
                (v6(1), Duration::from_secs(5), false),
                (v4(1), Duration::from_secs(5), false),
            ],
            log,
        );
        let start = Instant::now();
        let got = race(
            &[v6(1), v4(1)],
            Some(Duration::from_millis(300)),
            Duration::from_millis(50),
            connect,
        );
        assert!(matches!(got, Err(RaceError::Deadline)), "{got:?}");
        assert!(start.elapsed() < Duration::from_secs(1));
    }

    #[test]
    fn every_attempt_refused_reports_the_last_error() {
        let log = Arc::new(Mutex::new(Vec::new()));
        let connect = scripted(
            vec![
                (v6(1), Duration::ZERO, false),
                (v4(1), Duration::ZERO, false),
            ],
            log,
        );
        let got = race(
            &[v6(1), v4(1)],
            Some(Duration::from_secs(30)),
            Duration::from_secs(5),
            connect,
        );
        match got {
            Err(RaceError::Failed(e)) => assert_eq!(e.kind(), io::ErrorKind::NetworkUnreachable),
            other => panic!("{other:?}"),
        }
    }

    /// The agent speaks HTTP over the racing transport, a pooled socket
    /// included.
    #[test]
    fn agent_fetches_over_the_racing_transport() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        std::thread::spawn(move || {
            let (mut s, _) = listener.accept().unwrap();
            for _ in 0..2 {
                let mut buf = [0u8; 1024];
                let mut got = Vec::new();
                while !got.windows(4).any(|w| w == b"\r\n\r\n") {
                    let n = s.read(&mut buf).unwrap();
                    got.extend_from_slice(&buf[..n]);
                }
                s.write_all(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\nok")
                    .unwrap();
            }
        });
        let agent = agent(
            ureq::Agent::config_builder()
                .timeout_connect(Some(Duration::from_secs(5)))
                .build(),
        );
        for _ in 0..2 {
            let body = agent
                .get(&format!("http://127.0.0.1:{port}/"))
                .call()
                .unwrap()
                .body_mut()
                .read_to_string()
                .unwrap();
            assert_eq!(body, "ok");
        }
    }
}
