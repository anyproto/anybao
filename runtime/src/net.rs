//! Outbound TCP for the host's HTTP clients: the connect race
//! (ADR-002 §1 "The connect race"; Happy Eyeballs, RFC 8305).
//!
//! [`agent`] builds a ureq agent whose TCP step is the race. `race` holds
//! the decisions, `dial` the sockets, `transport` the connected stream.

mod dial;
mod race;
mod transport;

use std::io;
use std::sync::Mutex;
use std::time::{Duration, Instant};

use ureq::config::Config;
use ureq::unversioned::resolver::DefaultResolver;
use ureq::unversioned::transport::{
    ConnectProxyConnector, ConnectionDetails, Connector, Either, LazyBuffers, RustlsConnector,
    Transport,
};
use ureq::{Error, ProxyProtocol, Timeout};

use race::RaceError;
pub use transport::TcpTransport;

/// RFC 8305 §5: the wait before the next connection attempt starts
/// while the earlier ones are still in flight.
pub const ATTEMPT_DELAY: Duration = Duration::from_millis(250);

/// The least time between two warnings that the first address lost.
const FALLBACK_WARN_EVERY: Duration = Duration::from_secs(600);

/// A ureq agent with the racing TCP connector, the CONNECT proxy and
/// rustls of ureq's default chain, and its default resolver.
pub fn agent(config: Config) -> ureq::Agent {
    let connector =
        ().chain(WarnOnSocksProxy)
            .chain(ConnectProxyConnector::default())
            .chain(HappyEyeballs)
            .chain(RustlsConnector::default());
    ureq::Agent::with_parts(config, connector, DefaultResolver::default())
}

/// ureq's default chain warns when the config names a SOCKS proxy that
/// the build cannot use; this chain has no SOCKS step either.
#[derive(Debug)]
struct WarnOnSocksProxy;

impl<In: Transport> Connector<In> for WarnOnSocksProxy {
    type Out = In;

    fn connect(
        &self,
        details: &ConnectionDetails,
        chained: Option<In>,
    ) -> Result<Option<Self::Out>, Error> {
        if chained.is_none()
            && details
                .config
                .proxy()
                .is_some_and(|p| is_socks(p.protocol()))
        {
            tracing::warn!("a SOCKS proxy is configured and not supported: connecting directly");
        }
        Ok(chained)
    }
}

fn is_socks(protocol: ProxyProtocol) -> bool {
    matches!(
        protocol,
        ProxyProtocol::Socks4
            | ProxyProtocol::Socks4A
            | ProxyProtocol::Socks5
            | ProxyProtocol::Socks5h
    )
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
        let won = race::race(&details.addrs, budget, ATTEMPT_DELAY, dial::MioDial::new()?)
            .map_err(|e| connect_error(e, details.timeout.reason))?;
        tracing::debug!(addr = %won.addr, attempt = won.attempt, "connected");
        if won.attempt > 0 && fallback_warning_is_due(Instant::now()) {
            tracing::warn!(
                first = %details.addrs[0],
                connected = %won.addr,
                "the first resolved address did not connect in time; another one did"
            );
        }
        let transport = transport(won.conn, details.config)?;
        (details.register_shutdown)(transport.shutdown_handle())?;
        Ok(Some(Either::B(transport)))
    }
}

fn transport(stream: std::net::TcpStream, config: &Config) -> io::Result<TcpTransport> {
    if config.no_delay() {
        stream.set_nodelay(true)?;
    }
    Ok(TcpTransport::new(
        stream,
        LazyBuffers::new(config.input_buffer_size(), config.output_buffer_size()),
    ))
}

/// `reason` is the timeout that bounds the connect step.
fn connect_error(e: RaceError, reason: Timeout) -> Error {
    let timed_out = |e: &io::Error| e.kind() == io::ErrorKind::TimedOut;
    match e {
        // an address that answered "no" says more than the clock does
        RaceError::Deadline(Some(e)) if !timed_out(&e) => Error::Io(e),
        RaceError::Deadline(_) => Error::Timeout(reason),
        RaceError::Failed(e) if timed_out(&e) => Error::Timeout(Timeout::Connect),
        RaceError::Failed(e) => Error::Io(e),
    }
}

/// A dead address family makes every connection fall back: say so, but
/// not on every connection.
fn fallback_warning_is_due(now: Instant) -> bool {
    static LAST: Mutex<Option<Instant>> = Mutex::new(None);
    let mut last = LAST.lock().unwrap_or_else(|e| e.into_inner());
    let due = last.is_none_or(|t| now.duration_since(t) >= FALLBACK_WARN_EVERY);
    if due {
        *last = Some(now);
    }
    due
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::{TcpListener, TcpStream};

    fn refused() -> io::Error {
        io::ErrorKind::ConnectionRefused.into()
    }
    fn timed_out() -> io::Error {
        io::ErrorKind::TimedOut.into()
    }

    #[test]
    fn a_deadline_is_the_timeout_of_the_step_unless_an_address_refused() {
        let reason = Timeout::Global;
        for quiet in [None, Some(timed_out())] {
            let got = connect_error(RaceError::Deadline(quiet), reason);
            assert!(matches!(got, Error::Timeout(Timeout::Global)), "{got:?}");
        }
        match connect_error(RaceError::Deadline(Some(refused())), reason) {
            Error::Io(e) => assert_eq!(e.kind(), io::ErrorKind::ConnectionRefused),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn every_attempt_failed_is_its_last_error() {
        match connect_error(RaceError::Failed(refused()), Timeout::Global) {
            Error::Io(e) => assert_eq!(e.kind(), io::ErrorKind::ConnectionRefused),
            other => panic!("{other:?}"),
        }
        // the OS gave up on the last SYN before any budget did
        let got = connect_error(RaceError::Failed(timed_out()), Timeout::Global);
        assert!(matches!(got, Error::Timeout(Timeout::Connect)), "{got:?}");
        // not a timeout: a kind that only a failed thread spawn or a
        // full fd table gives
        let got = connect_error(
            RaceError::Failed(io::ErrorKind::WouldBlock.into()),
            Timeout::Global,
        );
        assert!(matches!(got, Error::Io(_)), "{got:?}");
    }

    #[test]
    fn the_fallback_warning_is_rate_limited() {
        let t0 = Instant::now();
        // the first call of the process may be another test's
        fallback_warning_is_due(t0);
        assert!(!fallback_warning_is_due(t0 + Duration::from_secs(1)));
        assert!(fallback_warning_is_due(t0 + FALLBACK_WARN_EVERY));
        assert!(!fallback_warning_is_due(
            t0 + FALLBACK_WARN_EVERY + Duration::from_secs(1)
        ));
    }

    #[test]
    fn the_transport_takes_no_delay_from_the_config() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        for no_delay in [true, false] {
            let stream = TcpStream::connect(addr).unwrap();
            let probe = stream.try_clone().unwrap();
            let config = ureq::Agent::config_builder().no_delay(no_delay).build();
            transport(stream, &config).unwrap();
            assert_eq!(probe.nodelay().unwrap(), no_delay);
        }
    }

    #[test]
    fn socks_is_every_socks_protocol_and_no_other() {
        use ProxyProtocol::*;
        for p in [Socks4, Socks4A, Socks5, Socks5h] {
            assert!(is_socks(p), "{p:?}");
        }
        for p in [Http, Https] {
            assert!(!is_socks(p), "{p:?}");
        }
    }

    /// Serve `responses` requests on one accepted socket, then hold it.
    fn serve(listener: TcpListener, responses: usize) {
        std::thread::spawn(move || {
            let (mut s, _) = listener.accept().unwrap();
            for _ in 0..responses {
                let mut buf = [0u8; 1024];
                let mut got = Vec::new();
                while !got.windows(4).any(|w| w == b"\r\n\r\n") {
                    let n = s.read(&mut buf).unwrap();
                    assert_ne!(n, 0, "the client closed the socket in a request");
                    got.extend_from_slice(&buf[..n]);
                }
                s.write_all(b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\n\r\nok")
                    .unwrap();
            }
            // hold the socket open until the client closes it
            while s.read(&mut [0u8; 64]).is_ok_and(|n| n > 0) {}
        });
    }

    fn test_agent() -> ureq::Agent {
        agent(
            ureq::Agent::config_builder()
                .timeout_connect(Some(Duration::from_secs(5)))
                .timeout_global(Some(Duration::from_secs(5)))
                .build(),
        )
    }

    /// The agent speaks HTTP over the racing transport, and the second
    /// request goes over the pooled socket: the server accepts only one.
    #[test]
    fn agent_fetches_over_the_racing_transport() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        serve(listener, 2);
        let agent = test_agent();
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

    /// The connector registers the socket with the agent: a shutdown
    /// ends a read that waits on a silent server.
    #[test]
    fn agent_shutdown_interrupts_a_blocked_read() {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        serve(listener, 0);
        let agent = agent(
            ureq::Agent::config_builder()
                .timeout_global(Some(Duration::from_secs(30)))
                .build(),
        );
        let worker = {
            let agent = agent.clone();
            std::thread::spawn(move || agent.get(&format!("http://127.0.0.1:{port}/")).call())
        };
        std::thread::sleep(Duration::from_millis(200));
        let start = Instant::now();
        agent.shutdown();
        assert!(worker.join().unwrap().is_err());
        assert!(
            start.elapsed() < Duration::from_secs(5),
            "{:?}",
            start.elapsed()
        );
    }

    #[test]
    fn a_closed_port_is_an_io_error_not_a_timeout() {
        let port = TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
            .port();
        let got = test_agent()
            .get(&format!("http://127.0.0.1:{port}/"))
            .call();
        match got {
            Err(Error::Io(e)) => assert_eq!(e.kind(), io::ErrorKind::ConnectionRefused),
            other => panic!("{other:?}"),
        }
    }
}
