//! The sockets of a connection race (ADR-002 §1 "The connect race"):
//! non-blocking connects on one poll, so the race needs no thread and
//! a lost attempt closes the moment the race ends.

use std::collections::VecDeque;
use std::io;
use std::net::{SocketAddr, TcpStream};
use std::time::{Duration, Instant};

use mio::{Events, Interest, Poll, Token};

use super::race::Dial;

pub(crate) struct MioDial {
    poll: Poll,
    events: Events,
    begin: Instant,
    /// By attempt id; `None` once the attempt ended.
    attempts: Vec<Option<mio::net::TcpStream>>,
    ended: VecDeque<(usize, io::Result<TcpStream>)>,
}

impl MioDial {
    pub(crate) fn new() -> io::Result<Self> {
        Ok(Self {
            poll: Poll::new()?,
            events: Events::with_capacity(16),
            begin: Instant::now(),
            attempts: Vec::new(),
            ended: VecDeque::new(),
        })
    }

    /// mio's connect recipe: after a writable event the socket has an
    /// error, has a peer, or is still on its way.
    fn settle(&mut self, id: usize) {
        let Some(mut stream) = self.attempts.get_mut(id).and_then(Option::take) else {
            return;
        };
        let result = match stream.take_error() {
            Ok(Some(e)) | Err(e) => Err(e),
            Ok(None) => match stream.peer_addr() {
                Ok(_) => {
                    let _ = self.poll.registry().deregister(&mut stream);
                    let stream = TcpStream::from(stream);
                    stream.set_nonblocking(false).map(|()| stream)
                }
                Err(e) if still_connecting(&e) => {
                    self.attempts[id] = Some(stream);
                    return;
                }
                Err(e) => Err(e),
            },
        };
        self.ended.push_back((id, result));
    }
}

fn still_connecting(e: &io::Error) -> bool {
    #[cfg(unix)]
    if e.raw_os_error() == Some(libc::EINPROGRESS) {
        return true;
    }
    e.kind() == io::ErrorKind::NotConnected
}

impl Dial for MioDial {
    type Conn = TcpStream;

    fn now(&self) -> Duration {
        self.begin.elapsed()
    }

    fn start(&mut self, id: usize, addr: SocketAddr) -> io::Result<()> {
        let mut stream = mio::net::TcpStream::connect(addr)?;
        self.poll
            .registry()
            .register(&mut stream, Token(id), Interest::WRITABLE)?;
        if self.attempts.len() <= id {
            self.attempts.resize_with(id + 1, || None);
        }
        self.attempts[id] = Some(stream);
        Ok(())
    }

    fn wait(
        &mut self,
        timeout: Option<Duration>,
    ) -> io::Result<Option<(usize, io::Result<TcpStream>)>> {
        if self.ended.is_empty() {
            match self.poll.poll(&mut self.events, timeout) {
                // a signal: the race reads the clock again
                Err(e) if e.kind() == io::ErrorKind::Interrupted => return Ok(None),
                Err(e) => return Err(e),
                Ok(()) => {}
            }
            let ready: Vec<usize> = self.events.iter().map(|e| e.token().0).collect();
            for id in ready {
                self.settle(id);
            }
        }
        Ok(self.ended.pop_front())
    }
}

#[cfg(test)]
mod tests {
    use super::super::race::{race, RaceError};
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;

    const DELAY: Duration = Duration::from_millis(250);

    fn listener() -> (TcpListener, SocketAddr) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = listener.local_addr().unwrap();
        (listener, addr)
    }

    /// A loopback port that nothing listens on.
    fn refused() -> SocketAddr {
        listener().1
    }

    #[test]
    fn the_winner_is_a_blocking_connected_socket() {
        let (listener, addr) = listener();
        let won = race(
            &[addr],
            Some(Duration::from_secs(5)),
            DELAY,
            MioDial::new().unwrap(),
        )
        .unwrap();
        assert_eq!((won.addr, won.attempt), (addr, 0));
        let (mut peer, _) = listener.accept().unwrap();
        let mut conn = won.conn;
        conn.write_all(b"ping").unwrap();
        let mut buf = [0u8; 4];
        peer.read_exact(&mut buf).unwrap();
        assert_eq!(&buf, b"ping");
        // blocking: a read with nothing to read waits for the peer
        peer.write_all(b"pong").unwrap();
        conn.read_exact(&mut buf).unwrap();
        assert_eq!(&buf, b"pong");
    }

    #[test]
    fn a_refused_address_gives_way_to_the_next_at_once() {
        let (_listener, live) = listener();
        let start = Instant::now();
        let won = race(
            &[refused(), live],
            Some(Duration::from_secs(5)),
            Duration::from_secs(3),
            MioDial::new().unwrap(),
        )
        .unwrap();
        assert_eq!((won.addr, won.attempt), (live, 1));
        assert!(
            start.elapsed() < Duration::from_secs(1),
            "{:?}",
            start.elapsed()
        );
    }

    /// A loopback address that gives no answer to a SYN, as a dead
    /// path does: Linux drops the SYN when the accept queue is full.
    #[cfg(target_os = "linux")]
    fn silent() -> (TcpListener, Vec<TcpStream>, SocketAddr) {
        use std::os::fd::AsRawFd;
        let (listener, addr) = listener();
        // SAFETY: `listen` on a socket this test owns; it only sets the
        // queue length.
        assert_eq!(unsafe { libc::listen(listener.as_raw_fd(), 0) }, 0);
        let mut fill = Vec::new();
        for _ in 0..8 {
            match TcpStream::connect_timeout(&addr, Duration::from_millis(200)) {
                Ok(stream) => fill.push(stream),
                Err(_) => return (listener, fill, addr),
            }
        }
        panic!("the accept queue never filled");
    }

    /// The 10 Dec case on real sockets: the first address is silent,
    /// the second one answers. The poll's timeout starts the second.
    #[cfg(target_os = "linux")]
    #[test]
    fn a_silent_address_gives_way_after_one_delay() {
        let (_held, _fill, dead) = silent();
        let (_listener, live) = listener();
        let delay = Duration::from_millis(100);
        let start = Instant::now();
        let won = race(
            &[dead, live],
            Some(Duration::from_secs(10)),
            delay,
            MioDial::new().unwrap(),
        )
        .unwrap();
        assert_eq!((won.addr, won.attempt), (live, 1));
        let took = start.elapsed();
        assert!(took >= delay && took < Duration::from_secs(2), "{took:?}");
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_silent_address_alone_is_the_deadline() {
        let (_held, _fill, dead) = silent();
        let budget = Duration::from_millis(300);
        let start = Instant::now();
        let got = race(&[dead], Some(budget), DELAY, MioDial::new().unwrap());
        assert!(matches!(got, Err(RaceError::Deadline(None))), "{got:?}");
        let took = start.elapsed();
        assert!(took >= budget && took < Duration::from_secs(2), "{took:?}");
    }

    #[test]
    fn every_address_refused_is_the_refusal() {
        let got = race(
            &[refused(), refused()],
            Some(Duration::from_secs(5)),
            DELAY,
            MioDial::new().unwrap(),
        );
        match got {
            Err(RaceError::Failed(e)) => assert_eq!(e.kind(), io::ErrorKind::ConnectionRefused),
            other => panic!("{other:?}"),
        }
    }
}
