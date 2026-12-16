//! A plain TCP transport (ADR-002 §1 "The connect race"). ureq's own is
//! private, so this is a copy of `unversioned/transport/tcp.rs` and
//! `tcp/read.rs` as at ureq 3.5.2: when the ureq pin in `Cargo.toml`
//! moves, read those two files again and carry their changes over.

use std::io::{self, Read, Write};
use std::net::{Shutdown, TcpStream};
use std::sync::{Arc, Weak};
use std::time::{Duration, Instant};

use ureq::unversioned::transport::{Buffers, LazyBuffers, NextTimeout, ShutdownHandle, Transport};
use ureq::{Error, Timeout};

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
        let _ = self.0.shutdown(Shutdown::Both);
    }
}

impl TcpTransport {
    pub(crate) fn new(stream: TcpStream, buffers: LazyBuffers) -> Self {
        Self {
            stream: Arc::new(Socket(stream)),
            buffers,
            timeout_read: None,
            timeout_write: None,
        }
    }

    pub(crate) fn shutdown_handle(&self) -> Weak<dyn ShutdownHandle> {
        Arc::downgrade(&self.stream) as Weak<dyn ShutdownHandle>
    }
}

/// A spent budget is a timeout, not a zero-length socket timeout (which
/// the OS refuses).
fn check(timeout: NextTimeout) -> Result<NextTimeout, Error> {
    if timeout.after.is_zero() {
        Err(Error::Timeout(timeout.reason))
    } else {
        Ok(timeout)
    }
}

/// Set a socket timeout only when it changes: one syscall less per read.
fn maybe_update_timeout(
    wanted: Option<Duration>,
    previous: &mut Option<Duration>,
    set: impl FnOnce(Option<Duration>) -> io::Result<()>,
) -> io::Result<()> {
    if wanted != *previous {
        update_timeout(previous, wanted, || set(wanted))?;
    }
    Ok(())
}

fn update_timeout(
    previous: &mut Option<Duration>,
    timeout: Option<Duration>,
    set: impl FnOnce() -> io::Result<()>,
) -> io::Result<()> {
    match set() {
        Ok(()) => *previous = timeout,
        // macOS can refuse a timeout change after the peer closed with
        // unread request data; the read reports the outcome instead
        Err(e) if cfg!(target_os = "macos") && e.kind() == io::ErrorKind::InvalidInput => {}
        Err(e) => return Err(e),
    }
    Ok(())
}

/// A socket timeout shows as `WouldBlock` on Unix, `TimedOut` on Windows.
fn io_error(e: io::Error, reason: Timeout) -> Error {
    match e.kind() {
        io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock => Error::Timeout(reason),
        _ => Error::Io(e),
    }
}

/// Read, and retry a read that a signal interrupted with the time that
/// is left — not the whole timeout again. Linux does not restart a
/// socket read under `SO_RCVTIMEO`, even with `SA_RESTART`. With no
/// timeout the interruption is the caller's own: it is returned.
fn read_retrying_interrupts<R: Read>(
    reader: &mut R,
    buf: &mut [u8],
    timeout: Option<Duration>,
    mut elapsed: impl FnMut() -> Duration,
    mut set_timeout: impl FnMut(&mut R, Duration) -> io::Result<()>,
) -> io::Result<usize> {
    loop {
        match reader.read(buf) {
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {
                let Some(timeout) = timeout else {
                    return Err(e);
                };
                let left = timeout.saturating_sub(elapsed());
                if left.is_zero() {
                    return Err(io::ErrorKind::TimedOut.into());
                }
                set_timeout(reader, left)?;
            }
            result => return result,
        }
    }
}

impl Transport for TcpTransport {
    fn buffers(&mut self) -> &mut dyn Buffers {
        &mut self.buffers
    }

    fn transmit_output(&mut self, amount: usize, timeout: NextTimeout) -> Result<(), Error> {
        let timeout = check(timeout.for_write())?;
        let stream = &self.stream.0;
        maybe_update_timeout(
            timeout.not_zero().map(|t| *t),
            &mut self.timeout_write,
            |t| stream.set_write_timeout(t),
        )?;
        let output = &self.buffers.output()[..amount];
        (&self.stream.0)
            .write_all(output)
            .map_err(|e| io_error(e, timeout.reason))
    }

    fn await_input(&mut self, timeout: NextTimeout) -> Result<bool, Error> {
        let timeout = check(timeout.for_read())?;
        let wanted = timeout.not_zero().map(|t| *t);
        let stream = &self.stream.0;
        maybe_update_timeout(wanted, &mut self.timeout_read, |t| {
            stream.set_read_timeout(t)
        })?;
        let input = self.buffers.input_append_buf();
        let started = Instant::now();
        let mut reader = &self.stream.0;
        let timeout_read = &mut self.timeout_read;
        let amount = read_retrying_interrupts(
            &mut reader,
            input,
            wanted,
            || started.elapsed(),
            // the cache follows, so the next read arms the full value again
            |stream, left| {
                update_timeout(timeout_read, Some(left), || {
                    stream.set_read_timeout(Some(left))
                })
            },
        )
        .map_err(|e| io_error(e, timeout.reason))?;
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
    use proptest::prelude::*;

    fn secs(s: u64) -> Duration {
        Duration::from_secs(s)
    }

    /// Scripted reads and clock readings; what the caller got and every
    /// timeout that was armed.
    fn scripted_read(
        outcomes: Vec<io::Result<usize>>,
        timeout: Option<Duration>,
        elapsed: Vec<Duration>,
    ) -> (io::Result<usize>, Vec<Duration>) {
        struct Script(std::vec::IntoIter<io::Result<usize>>);
        impl Read for Script {
            fn read(&mut self, _: &mut [u8]) -> io::Result<usize> {
                self.0.next().unwrap()
            }
        }
        let mut elapsed = elapsed.into_iter();
        let mut armed = vec![];
        let result = read_retrying_interrupts(
            &mut Script(outcomes.into_iter()),
            &mut [0; 8],
            timeout,
            || elapsed.next().unwrap(),
            |_, left| {
                armed.push(left);
                Ok(())
            },
        );
        (result, armed)
    }

    fn interrupted() -> io::Result<usize> {
        Err(io::ErrorKind::Interrupted.into())
    }

    #[test]
    fn an_interrupted_read_is_retried_with_the_time_left() {
        let (result, armed) = scripted_read(
            vec![interrupted(), interrupted(), Ok(3)],
            Some(secs(10)),
            vec![secs(3), secs(7)],
        );
        assert_eq!(result.unwrap(), 3);
        assert_eq!(armed, vec![secs(7), secs(3)]);
    }

    #[test]
    fn only_an_interrupted_read_is_retried() {
        let (result, armed) = scripted_read(
            vec![
                interrupted(),
                Err(io::ErrorKind::ConnectionReset.into()),
                Ok(3),
            ],
            Some(secs(10)),
            vec![secs(1)],
        );
        assert_eq!(result.unwrap_err().kind(), io::ErrorKind::ConnectionReset);
        assert_eq!(armed, vec![secs(9)]);
    }

    #[test]
    fn with_no_timeout_the_interruption_is_returned() {
        let (result, armed) = scripted_read(vec![interrupted(), Ok(3)], None, vec![]);
        assert_eq!(result.unwrap_err().kind(), io::ErrorKind::Interrupted);
        assert!(armed.is_empty());
    }

    proptest! {
        /// Any number of signals, at any moments: the read never waits
        /// past its timeout. Each retry arms exactly the time that is
        /// left, and the read times out at the first signal that comes
        /// with no time left.
        #[test]
        fn signals_never_extend_a_read(
            timeout in 1u64..10_000,
            steps in proptest::collection::vec(0u64..4_000, 0..12),
        ) {
            // the clock at each interruption: it only moves forward
            let clock: Vec<u64> = steps
                .iter()
                .scan(0u64, |now, step| {
                    *now += step;
                    Some(*now)
                })
                .collect();
            let mut outcomes: Vec<io::Result<usize>> =
                clock.iter().map(|_| interrupted()).collect();
            outcomes.push(Ok(3));
            let (result, armed) = scripted_read(
                outcomes,
                Some(Duration::from_millis(timeout)),
                clock.iter().map(|t| Duration::from_millis(*t)).collect(),
            );
            let in_time: Vec<u64> = clock.iter().copied().take_while(|t| *t < timeout).collect();
            let want: Vec<Duration> = in_time
                .iter()
                .map(|t| Duration::from_millis(timeout - t))
                .collect();
            prop_assert_eq!(armed, want);
            if in_time.len() == clock.len() {
                prop_assert_eq!(result.unwrap(), 3);
            } else {
                prop_assert_eq!(result.unwrap_err().kind(), io::ErrorKind::TimedOut);
            }
        }
    }

    #[test]
    fn a_timeout_is_set_once_and_kept_when_the_setter_fails() {
        let mut previous = None;
        let mut calls = 0;
        for _ in 0..2 {
            maybe_update_timeout(Some(secs(2)), &mut previous, |_| {
                calls += 1;
                Ok(())
            })
            .unwrap();
        }
        assert_eq!((previous, calls), (Some(secs(2)), 1));
        let error = update_timeout(&mut previous, Some(secs(5)), || {
            Err(io::ErrorKind::PermissionDenied.into())
        })
        .unwrap_err();
        assert_eq!(error.kind(), io::ErrorKind::PermissionDenied);
        assert_eq!(previous, Some(secs(2)));
    }

    #[test]
    fn a_socket_timeout_is_the_reason_of_the_step() {
        for kind in [io::ErrorKind::TimedOut, io::ErrorKind::WouldBlock] {
            let got = io_error(kind.into(), Timeout::RecvBody);
            assert!(matches!(got, Error::Timeout(Timeout::RecvBody)), "{got:?}");
        }
        let got = io_error(io::ErrorKind::ConnectionReset.into(), Timeout::RecvBody);
        assert!(matches!(got, Error::Io(_)), "{got:?}");
    }
}
