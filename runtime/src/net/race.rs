//! The connection race (ADR-002 §1 "The connect race"): the decisions,
//! with no socket and no clock of their own — both come through [`Dial`].

use std::io;
use std::net::SocketAddr;
use std::time::Duration;

/// RFC 8305 §5: no attempt starts within 10 ms of the one before.
pub(crate) const ATTEMPT_FLOOR: Duration = Duration::from_millis(10);

/// The sockets and the clock of one race. Dropping it closes every
/// attempt still in flight.
pub(crate) trait Dial {
    type Conn;

    /// Monotonic time from any fixed origin.
    fn now(&self) -> Duration;

    /// Start attempt `id`. An error is that attempt's failure.
    fn start(&mut self, id: usize, addr: SocketAddr) -> io::Result<()>;

    /// The next attempt that ended; `None` when `timeout` passes first
    /// or the wait is cut short. An outer error is the dial's own.
    #[allow(clippy::type_complexity)]
    fn wait(
        &mut self,
        timeout: Option<Duration>,
    ) -> io::Result<Option<(usize, io::Result<Self::Conn>)>>;
}

/// The attempt that connected first.
#[derive(Debug)]
pub(crate) struct Won<C> {
    pub conn: C,
    pub addr: SocketAddr,
    /// Its place in the start order; 0 is the resolver's first address.
    pub attempt: usize,
}

/// Why no attempt connected.
#[derive(Debug)]
pub(crate) enum RaceError {
    /// The budget ran out with attempts in flight or not yet started;
    /// the last failure, when one came.
    Deadline(Option<io::Error>),
    /// Every attempt ended, or the dial itself failed; the last error.
    Failed(io::Error),
}

/// Race the addresses over `dial`; the first attempt that connects wins.
/// `budget` bounds the whole race, `None` waits for ever. `delay` is the
/// pace of the starts while nothing fails.
pub(crate) fn race<D: Dial>(
    addrs: &[SocketAddr],
    budget: Option<Duration>,
    delay: Duration,
    mut dial: D,
) -> Result<Won<D::Conn>, RaceError> {
    let order = interleave(addrs);
    let begin = dial.now();
    // a budget past the clock's range is no deadline
    let deadline = budget.and_then(|b| begin.checked_add(b));
    let mut next = 0;
    let mut in_flight = 0usize;
    let mut last: Option<io::Error> = None;
    // the next attempt starts at `due`, and never before `floor`
    let (mut floor, mut due) = (begin, begin);
    loop {
        let now = dial.now();
        let left = deadline.map(|d| d.saturating_sub(now));
        if left == Some(Duration::ZERO) {
            // the caller may be late: what ended while it was away still
            // counts, and a socket that connected still wins
            loop {
                match dial.wait(Some(Duration::ZERO)) {
                    Ok(Some((id, Ok(conn)))) => return Ok(won(conn, &order, id)),
                    Ok(Some((id, Err(e)))) => {
                        tracing::debug!(addr = %order[id], error = %e, "connect attempt failed");
                        last = Some(e);
                    }
                    Ok(None) | Err(_) => return Err(RaceError::Deadline(last)),
                }
            }
        }
        if next < order.len() && now >= due {
            let (id, addr) = (next, order[next]);
            next += 1;
            floor = now.saturating_add(ATTEMPT_FLOOR);
            match dial.start(id, addr) {
                Ok(()) => {
                    in_flight += 1;
                    due = now.saturating_add(gap(delay, left));
                }
                Err(e) => {
                    tracing::debug!(%addr, error = %e, "connect attempt failed");
                    last = Some(e);
                    due = floor;
                }
            }
            continue;
        }
        if in_flight == 0 && next == order.len() {
            return Err(RaceError::Failed(last.unwrap_or_else(|| {
                io::Error::new(io::ErrorKind::AddrNotAvailable, "no address to connect to")
            })));
        }
        // wait for a result, the next start, or the deadline
        let until_start = (next < order.len()).then(|| due.saturating_sub(now));
        let wait = match (until_start, left) {
            (Some(a), Some(b)) => Some(a.min(b)),
            (a, b) => a.or(b),
        };
        match dial.wait(wait) {
            Err(e) => return Err(RaceError::Failed(e)),
            Ok(None) => {}
            Ok(Some((id, Ok(conn)))) => return Ok(won(conn, &order, id)),
            Ok(Some((id, Err(e)))) => {
                in_flight -= 1;
                tracing::debug!(addr = %order[id], error = %e, "connect attempt failed");
                last = Some(e);
                // a failed attempt is replaced as soon as the floor allows
                due = floor;
            }
        }
    }
}

fn won<C>(conn: C, order: &[SocketAddr], id: usize) -> Won<C> {
    Won {
        conn,
        addr: order[id],
        attempt: id,
    }
}

/// The wait before the next start: `delay`, at most half of the budget
/// that is left (a short budget still reaches the second address), at
/// least the floor.
pub(crate) fn gap(delay: Duration, left: Option<Duration>) -> Duration {
    left.map_or(delay, |left| delay.min(left / 2))
        .max(ATTEMPT_FLOOR)
}

/// RFC 8305 §4: the resolver's order within each family, the families
/// alternating, the first family of the list first.
pub(crate) fn interleave(addrs: &[SocketAddr]) -> Vec<SocketAddr> {
    let Some(first) = addrs.first() else {
        return Vec::new();
    };
    let (lead, other): (Vec<SocketAddr>, Vec<SocketAddr>) = addrs
        .iter()
        .copied()
        .partition(|a| a.is_ipv6() == first.is_ipv6());
    let mut out = Vec::with_capacity(addrs.len());
    let (mut lead, mut other) = (lead.into_iter(), other.into_iter());
    loop {
        match (lead.next(), other.next()) {
            (None, None) => return out,
            (a, b) => out.extend(a.into_iter().chain(b)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;
    use std::cell::RefCell;
    use std::net::{Ipv4Addr, Ipv6Addr};
    use std::rc::Rc;

    fn v6(n: u16) -> SocketAddr {
        SocketAddr::from((Ipv6Addr::new(0x2001, 0xdb8, 0, 0, 0, 0, 0, n), 443))
    }
    fn v4(n: u8) -> SocketAddr {
        SocketAddr::from((Ipv4Addr::new(192, 0, 2, n), 443))
    }
    fn ms(n: u64) -> Duration {
        Duration::from_millis(n)
    }

    static KINDS: [io::ErrorKind; 3] = [
        io::ErrorKind::ConnectionRefused,
        io::ErrorKind::NetworkUnreachable,
        io::ErrorKind::TimedOut,
    ];

    /// What the simulated network does with one address.
    #[derive(Clone, Copy, Debug, PartialEq)]
    enum Fate {
        /// The handshake completes this long after the start.
        Connect(u64),
        /// The attempt fails this long after the start.
        Fail(u64, io::ErrorKind),
        /// `connect()` itself fails: no route to that family.
        Refuse(io::ErrorKind),
        /// No answer, ever: the 10 Dec IPv6 path.
        Silent,
    }

    #[derive(Debug, PartialEq)]
    enum Seen {
        Start(Duration, usize, SocketAddr),
        End(Duration, usize, Result<(), io::ErrorKind>),
    }

    #[derive(Default)]
    struct Log {
        seen: Vec<Seen>,
        /// A wait with no timeout, and how many attempts had started.
        endless_waits: Vec<usize>,
        /// When the race dropped the dial, which closes every socket.
        closed: Option<Duration>,
    }

    /// A network on a virtual clock: `wait` jumps to the next thing that
    /// happens. `wakes` cuts waits short, as a signal does.
    struct Sim {
        now: Duration,
        fates: Vec<Fate>,
        in_flight: Vec<(Duration, usize, Fate)>,
        wakes: Vec<u64>,
        /// Waits left before the test calls the race endless.
        waits: usize,
        /// The caller comes back this late from its first wait that
        /// timed out: a thread that was not scheduled.
        stall: Option<u64>,
        log: Rc<RefCell<Log>>,
    }

    impl Drop for Sim {
        fn drop(&mut self) {
            self.log.borrow_mut().closed = Some(self.now);
        }
    }

    impl Dial for Sim {
        type Conn = usize;

        fn now(&self) -> Duration {
            self.now
        }

        fn start(&mut self, id: usize, addr: SocketAddr) -> io::Result<()> {
            let mut log = self.log.borrow_mut();
            log.seen.push(Seen::Start(self.now, id, addr));
            match self.fates[id] {
                Fate::Refuse(kind) => {
                    log.seen.push(Seen::End(self.now, id, Err(kind)));
                    Err(kind.into())
                }
                Fate::Silent => Ok(()),
                fate @ (Fate::Connect(t) | Fate::Fail(t, _)) => {
                    self.in_flight.push((self.now + ms(t), id, fate));
                    Ok(())
                }
            }
        }

        fn wait(
            &mut self,
            timeout: Option<Duration>,
        ) -> io::Result<Option<(usize, io::Result<usize>)>> {
            self.waits = self.waits.checked_sub(1).expect("the race does not end");
            let mut log = self.log.borrow_mut();
            let until = timeout.map(|t| self.now + t);
            let first = (0..self.in_flight.len()).min_by_key(|&i| self.in_flight[i].0);
            let event = first.filter(|&i| until.is_none_or(|u| self.in_flight[i].0 <= u));
            // the time of what would end this wait
            let end = match (event, until) {
                (Some(i), _) => self.in_flight[i].0,
                (None, Some(until)) => until,
                (None, None) => {
                    let started = started(&log.seen);
                    log.endless_waits.push(started);
                    return Err(io::Error::other("sim: nothing can happen any more"));
                }
            };
            if let Some(wake) = self.wakes.pop() {
                if self.now + ms(wake) < end {
                    self.now += ms(wake);
                    return Ok(None);
                }
            }
            self.now = self.now.max(end);
            let Some(i) = event else {
                if timeout.is_some_and(|t| !t.is_zero()) {
                    self.now += ms(self.stall.take().unwrap_or(0));
                }
                return Ok(None);
            };
            let (_, id, fate) = self.in_flight.swap_remove(i);
            Ok(Some(match fate {
                Fate::Connect(_) => {
                    log.seen.push(Seen::End(self.now, id, Ok(())));
                    (id, Ok(id))
                }
                Fate::Fail(_, kind) => {
                    log.seen.push(Seen::End(self.now, id, Err(kind)));
                    (id, Err(kind.into()))
                }
                Fate::Refuse(_) | Fate::Silent => unreachable!("never in flight"),
            }))
        }
    }

    fn started(seen: &[Seen]) -> usize {
        seen.iter().filter(|s| matches!(s, Seen::Start(..))).count()
    }

    /// One simulated race: the addresses (true = IPv6) with their fates,
    /// in the resolver's order.
    #[derive(Clone, Debug)]
    struct Case {
        hosts: Vec<(bool, Fate)>,
        budget: Option<u64>,
        delay: u64,
        wakes: Vec<u64>,
    }

    struct Ran {
        addrs: Vec<SocketAddr>,
        result: Result<Won<usize>, RaceError>,
        end: Duration,
        log: Log,
    }

    fn run(case: &Case) -> Ran {
        run_stalled(case, None)
    }

    fn run_stalled(case: &Case, stall: Option<u64>) -> Ran {
        let addrs: Vec<SocketAddr> = case
            .hosts
            .iter()
            .enumerate()
            .map(|(i, (six, _))| if *six { v6(i as u16) } else { v4(i as u8) })
            .collect();
        // the sim looks a fate up by attempt id: the start order
        let fates = interleave(&addrs)
            .iter()
            .map(|a| case.hosts[addrs.iter().position(|b| a == b).unwrap()].1)
            .collect();
        let log = Rc::new(RefCell::new(Log::default()));
        let begin = ms(1_000);
        let sim = Sim {
            now: begin,
            fates,
            in_flight: Vec::new(),
            wakes: case.wakes.clone(),
            waits: 1_000,
            stall,
            log: log.clone(),
        };
        let result = race(&addrs, case.budget.map(ms), ms(case.delay), sim);
        let log = Rc::try_unwrap(log).ok().unwrap().into_inner();
        let end = log.closed.expect("the race returned with its sockets open");
        Ran {
            addrs,
            result,
            end,
            log,
        }
    }

    fn fate() -> impl Strategy<Value = Fate> {
        let kind = || proptest::sample::select(&KINDS[..]);
        prop_oneof![
            3 => (0u64..800).prop_map(Fate::Connect),
            3 => ((0u64..800), kind()).prop_map(|(t, k)| Fate::Fail(t, k)),
            1 => kind().prop_map(Fate::Refuse),
            3 => Just(Fate::Silent),
        ]
    }

    fn case() -> impl Strategy<Value = Case> {
        (
            proptest::collection::vec((any::<bool>(), fate()), 0..9),
            proptest::option::weighted(0.85, 1u64..3_000),
            prop_oneof![Just(250u64), 1u64..600],
            proptest::collection::vec(1u64..120, 0..6),
        )
            .prop_map(|(hosts, budget, delay, wakes)| Case {
                hosts,
                budget,
                delay,
                wakes,
            })
    }

    /// The rules of ADR-002 §1 "The connect race", checked on what the
    /// network saw.
    fn check(case: &Case, ran: &Ran) -> Result<(), TestCaseError> {
        let begin = ms(1_000);
        let deadline = case.budget.map(|b| begin + ms(b));
        let order = interleave(&ran.addrs);
        let seen = &ran.log.seen;
        let starts: Vec<(Duration, usize, SocketAddr)> = seen
            .iter()
            .filter_map(|s| match s {
                Seen::Start(t, id, addr) => Some((*t, *id, *addr)),
                _ => None,
            })
            .collect();

        // the start order: the families alternate, each address once
        for (k, (_, id, addr)) in starts.iter().enumerate() {
            prop_assert_eq!((*id, *addr), (k, order[k]));
        }
        if let Some(deadline) = deadline {
            prop_assert!(ran.end <= deadline, "the race outlived its budget");
        }

        // the pace: never two starts within the floor; while addresses
        // remain, the next start is at most one gap after the last
        let pace = |from: Duration| gap(ms(case.delay), deadline.map(|d| d.saturating_sub(from)));
        for pair in starts.windows(2) {
            let (a, b) = (pair[0].0, pair[1].0);
            prop_assert!(b - a >= ATTEMPT_FLOOR, "starts {:?} apart", b - a);
            prop_assert!(b - a <= pace(a), "{:?} between starts", b - a);
        }
        if let (Some((last, ..)), true) = (starts.last(), starts.len() < order.len()) {
            prop_assert!(
                ran.end <= *last + pace(*last) || Some(ran.end) == deadline,
                "an address was left unstarted past its turn"
            );
        }

        // a failure brings the next start forward, to the floor
        for (at, s) in seen.iter().enumerate() {
            let Seen::End(failed, _, Err(_)) = s else {
                continue;
            };
            let before = started(&seen[..at]);
            if before == order.len() {
                continue;
            }
            let by = (*failed).max(starts[before - 1].0 + ATTEMPT_FLOOR);
            match starts.get(before) {
                Some((next, ..)) => prop_assert!(*next <= by, "a failure did not bring a start"),
                None => prop_assert!(ran.end <= by, "a failure did not bring a start"),
            }
        }

        // the result
        let success = |id: usize| match (case_fate(case, &ran.addrs, order[id]), starts.get(id)) {
            (Fate::Connect(t), Some((s, ..))) => Some(*s + ms(t)),
            _ => None,
        };
        let earliest = (0..order.len()).filter_map(success).min();
        let failures: Vec<io::ErrorKind> = seen
            .iter()
            .filter_map(|s| match s {
                Seen::End(_, _, Err(kind)) => Some(*kind),
                _ => None,
            })
            .collect();
        match &ran.result {
            Ok(won) => {
                prop_assert_eq!(won.addr, order[won.attempt]);
                prop_assert_eq!(won.conn, won.attempt);
                // the first socket wins, at the moment it connects
                prop_assert_eq!(success(won.attempt), Some(ran.end));
                prop_assert_eq!(earliest, Some(ran.end));
            }
            Err(RaceError::Deadline(last)) => {
                prop_assert_eq!(Some(ran.end), deadline);
                prop_assert!(earliest.is_none_or(|t| t > ran.end), "a success was missed");
                prop_assert_eq!(last.as_ref().map(|e| e.kind()), failures.last().copied());
            }
            Err(RaceError::Failed(e)) if !ran.log.endless_waits.is_empty() => {
                // no budget, and every attempt left is silent: the wait
                // for ever is right only once every address has started
                prop_assert_eq!(case.budget, None);
                prop_assert_eq!(&ran.log.endless_waits, &vec![order.len()]);
                prop_assert_eq!(e.kind(), io::ErrorKind::Other);
            }
            Err(RaceError::Failed(e)) => {
                // every address was tried and every attempt failed
                prop_assert_eq!(starts.len(), order.len());
                prop_assert_eq!(failures.len(), order.len());
                let want = failures.last().copied();
                prop_assert_eq!(
                    Some(e.kind()),
                    want.or(Some(io::ErrorKind::AddrNotAvailable))
                );
            }
        }
        Ok(())
    }

    fn case_fate(case: &Case, addrs: &[SocketAddr], addr: SocketAddr) -> Fate {
        case.hosts[addrs.iter().position(|a| *a == addr).unwrap()].1
    }

    proptest! {
        #![proptest_config(ProptestConfig::with_cases(2_000))]

        #[test]
        fn the_race_keeps_its_rules(case in case()) {
            check(&case, &run(&case))?;
        }

        /// The 10 Dec case, for any shape of host: one family gives no
        /// answer, the other works. The race connects one gap after
        /// the start, whatever the budget.
        #[test]
        fn a_dead_family_costs_one_gap(
            dead in 1usize..9,
            alive in 1usize..9,
            dead_is_v6: bool,
            handshake in 0u64..200,
            budget in proptest::option::of(500u64..60_000),
        ) {
            let mut hosts = vec![(dead_is_v6, Fate::Silent); dead];
            hosts.extend(vec![(!dead_is_v6, Fate::Connect(handshake)); alive]);
            let case = Case { hosts, budget, delay: 250, wakes: Vec::new() };
            let ran = run(&case);
            check(&case, &ran)?;
            let won = ran.result.unwrap();
            prop_assert_eq!(won.attempt, 1);
            prop_assert_eq!(won.addr.is_ipv6(), !dead_is_v6);
            let first_gap = gap(ms(250), budget.map(ms));
            prop_assert_eq!(ran.end, ms(1_000) + first_gap + ms(handshake));
        }

        /// A budget shorter than the delay still reaches the second
        /// address before it ends.
        #[test]
        fn a_short_budget_reaches_the_second_address(budget in 20u64..=250) {
            let hosts = vec![(true, Fate::Silent), (false, Fate::Connect(0))];
            let case = Case { hosts, budget: Some(budget), delay: 250, wakes: Vec::new() };
            let ran = run(&case);
            check(&case, &ran)?;
            prop_assert_eq!(ran.result.unwrap().attempt, 1);
        }

        /// A caller that comes back late, past the deadline, takes the
        /// socket that connected while it was away.
        #[test]
        fn a_late_caller_takes_the_socket_that_connected(
            budget in 100u64..2_000,
            handshake in 0u64..=100,
            late in 0u64..5_000,
        ) {
            // the handshake ends within the budget
            let handshake = budget * handshake / 100;
            let hosts = vec![(true, Fate::Connect(handshake)), (false, Fate::Silent)];
            let case = Case { hosts, budget: Some(budget), delay: 250, wakes: Vec::new() };
            let ran = run_stalled(&case, Some(budget + late));
            prop_assert_eq!(ran.result.unwrap().attempt, 0);
            // and with no socket connected, late is the deadline
            let hosts = vec![(true, Fate::Silent), (false, Fate::Silent)];
            let case = Case { hosts, budget: Some(budget), delay: 250, wakes: Vec::new() };
            let ran = run_stalled(&case, Some(budget + late));
            prop_assert!(matches!(ran.result, Err(RaceError::Deadline(None))));
        }

        #[test]
        fn interleave_alternates_and_keeps_each_family_in_order(
            six in proptest::collection::vec(any::<bool>(), 0..20),
        ) {
            let addrs: Vec<SocketAddr> = six
                .iter()
                .enumerate()
                .map(|(i, six)| if *six { v6(i as u16) } else { v4(i as u8) })
                .collect();
            let out = interleave(&addrs);
            let family = |six: bool, list: &[SocketAddr]| -> Vec<SocketAddr> {
                list.iter().copied().filter(|a| a.is_ipv6() == six).collect()
            };
            // nothing lost, nothing added, each family in the resolver's order
            prop_assert_eq!(out.len(), addrs.len());
            prop_assert_eq!(family(true, &out), family(true, &addrs));
            prop_assert_eq!(family(false, &out), family(false, &addrs));
            prop_assert_eq!(out.first(), addrs.first());
            // the families alternate for as long as both have addresses
            let pairs = family(true, &addrs).len().min(family(false, &addrs).len());
            for pair in out[..2 * pairs].chunks(2) {
                prop_assert_ne!(pair[0].is_ipv6(), pair[1].is_ipv6());
            }
        }
    }

    #[test]
    fn interleave_examples() {
        let got = interleave(&[v6(1), v6(2), v6(3), v4(1), v4(2)]);
        assert_eq!(got, vec![v6(1), v4(1), v6(2), v4(2), v6(3)]);
        assert_eq!(
            interleave(&[v4(1), v6(1), v6(2)]),
            vec![v4(1), v6(1), v6(2)]
        );
        assert!(interleave(&[]).is_empty());
    }

    /// The host of the incident: 8 AAAA then 8 A, IPv6 silent. IPv4 is
    /// the second attempt, 250 ms in — not the ninth, 2 s in.
    #[test]
    fn eight_silent_aaaa_then_eight_a() {
        let mut hosts = vec![(true, Fate::Silent); 8];
        hosts.extend(vec![(false, Fate::Connect(20)); 8]);
        let case = Case {
            hosts,
            budget: Some(30_000),
            delay: 250,
            wakes: Vec::new(),
        };
        let ran = run(&case);
        let won = ran.result.unwrap();
        assert_eq!((won.attempt, won.addr), (1, v4(8)));
        assert_eq!(ran.end, ms(1_000 + 250 + 20));
    }

    /// A refusal that came before the deadline is in the deadline's error.
    #[test]
    fn a_deadline_carries_the_last_failure() {
        let case = Case {
            hosts: vec![
                (true, Fate::Silent),
                (false, Fate::Fail(5, io::ErrorKind::ConnectionRefused)),
            ],
            budget: Some(1_000),
            delay: 250,
            wakes: Vec::new(),
        };
        match run(&case).result {
            Err(RaceError::Deadline(Some(e))) => {
                assert_eq!(e.kind(), io::ErrorKind::ConnectionRefused)
            }
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn a_budget_past_the_clock_is_no_deadline() {
        let sim = Sim {
            now: ms(1_000),
            fates: vec![Fate::Connect(5)],
            in_flight: Vec::new(),
            wakes: Vec::new(),
            waits: 1_000,
            stall: None,
            log: Rc::default(),
        };
        let won = race(&[v6(0)], Some(Duration::MAX), ms(250), sim).unwrap();
        assert_eq!(won.attempt, 0);
    }
}
