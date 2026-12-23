//! Active-instance election (ADR-015) — the `/v1/devices` registry
//! consumer. The winner rule lives SERVER-SIDE (the computed `active`
//! map on GET); this module registers presence and reports the verdict.
//! It never claims: the role moves only by a user action (§2) — the
//! bootstrap on the device that sets bao up, then a switch in a UI.

use crate::anyapi::Client;
use anyhow::{bail, Context as _, Result};
use serde_json::{json, Value};
use tracing::{info, warn};

/// anybao's slug in the registry's `apps` map (ADR-015 §1) — constant:
/// one account runs one bao; the agent *name* is presentation.
pub const APP_SLUG: &str = "bao";

/// Reconcile cadence (ADR-015 §4) — manual-switch latency ≤ one poll.
pub const POLL: std::time::Duration = std::time::Duration::from_secs(10);

/// One reconcile's outcome (ADR-015 §2): the gate value plus the
/// registry's claim holder — the peer every presence beat names
/// (ADR-025 §1 `winner`) and the standby log line points at (§5).
/// Serve keeps exactly ONE of these (`RunCtx::verdict`), written as a
/// whole after a takeover finishes re-arming, so a reader never sees
/// the gate of one reconcile beside the winner of another.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Verdict {
    pub active: bool,
    /// `active["bao"]` of the reply that produced the verdict; None
    /// when the registry names no claim holder
    pub winner: Option<String>,
    /// The highest claim `seq` among the reply's rows (ADR-015 §3):
    /// the claim behind `winner`. None without a registry or a claim.
    pub claim_seq: Option<i64>,
}

impl Verdict {
    /// The §4 degrade, a server without the devices API ONLY: gate
    /// permanently true, no winner.
    pub fn disabled() -> Self {
        Verdict {
            active: true,
            winner: None,
            claim_seq: None,
        }
    }

    /// Permanent standby (pruned, §4): gate false, no winner known.
    pub fn standby() -> Self {
        Verdict {
            active: false,
            winner: None,
            claim_seq: None,
        }
    }

    /// The ADR-015 §2 rule over one `GET /v1/devices` reply: active
    /// when the server names this device the winner, standby in every
    /// other case — another device holds the claim, or nobody does.
    pub fn of(reply: &Value, self_peer: &str, app: &str) -> Self {
        let winner = reply["active"][app].as_str().map(str::to_string);
        Verdict {
            active: winner.as_deref() == Some(self_peer),
            winner,
            claim_seq: top_claim_seq(reply, app),
        }
    }

    /// A renewed claim (ADR-015 §3): this device was the winner at
    /// `last` and still is, and the claim behind it is a newer one —
    /// someone chose "use this device" for the device that is already
    /// active. No gate change, but an explicit act: serve runs the
    /// takeover again.
    pub fn renewed(&self, last: &Verdict) -> bool {
        self.active
            && last.active
            && matches!((self.claim_seq, last.claim_seq), (Some(new), Some(old)) if new > old)
    }

    /// The log-line form: `ACTIVE` / `standby (the active bao is peer …)`.
    pub fn describe(&self) -> String {
        if self.active {
            return "ACTIVE".into();
        }
        match &self.winner {
            Some(w) => format!("standby (the active bao is peer {w})"),
            None => "standby (no device holds the bao claim — a user picks one in Settings ▸ Agent ▸ Devices)".into(),
        }
    }
}

/// Boot-time election state (ADR-015): the boot verdict (serve keeps
/// it as `RunCtx::verdict`, rewritten only by the election thread) +
/// this device's registry identity. `enabled: false` = the server
/// predates `/v1/devices` — gate permanently true, no thread (§4
/// degrade).
pub struct Election {
    pub enabled: bool,
    pub verdict: Verdict,
    pub self_peer: Option<String>,
    /// Tombstoned device (§4): unlike plain standby — which still
    /// fires the triggers pinned to this device (ADR-006 §4) — a
    /// pruned device runs NOTHING.
    pub pruned: bool,
}

impl Election {
    fn disabled() -> Self {
        Election {
            enabled: false,
            verdict: Verdict::disabled(),
            self_peer: None,
            pruned: false,
        }
    }

    /// This device's row is tombstoned (§4): the verdict can never
    /// change for this peer id, so no thread — gate permanently false.
    fn pruned() -> Self {
        Election {
            enabled: false,
            verdict: Verdict::standby(),
            self_peer: None,
            pruned: true,
        }
    }
}

/// The highest claim `seq` for `app` over the registry rows. The server
/// picks the winner by it (then `at`, then peer id), so while the
/// winner stays the same device, a higher value means a newer claim
/// that names that device again.
fn top_claim_seq(reply: &Value, app: &str) -> Option<i64> {
    reply["devices"]
        .as_array()?
        .iter()
        .filter_map(|d| d["activeClaims"][app]["seq"].as_i64())
        .max()
}

/// A device row's peer id — row id IS the peer id (SYN-165), but the
/// HTTP mapping may surface it as `peerId`.
fn peer_of(d: &Value) -> Option<&str> {
    d["id"].as_str().or_else(|| d["peerId"].as_str())
}

/// This device's peer id: the GET reply's `self`, falling back to the
/// PUT /me reply's row id — the runtime has no other route to it.
pub fn self_peer_of(get_reply: &Value, put_reply: &Value) -> Option<String> {
    get_reply["self"]
        .as_str()
        .or_else(|| peer_of(put_reply))
        .map(str::to_string)
}

/// The SDK's pruned-write sentinel (409): this device's row was
/// tombstoned — every self-row write is absorbed, forever, until a
/// fresh `any init` derives new peer keys.
const PRUNED: &str = "device.pruned";

/// One reconcile: a read and the rule, never a write. `None` on read
/// failure — the caller keeps the last verdict (a transient error must
/// not flap the gate, ADR-015 §4).
pub fn reconcile(client: &Client, self_peer: &str, app: &str) -> Option<Verdict> {
    let reply = client.list_devices().ok()?;
    Some(Verdict::of(&reply, self_peer, app))
}

/// The bootstrap's claim (ADR-015 §2, ADR-006 §0): the user sets bao up
/// on this device, so this device answers. The runtime's ONLY claim.
///
/// - `new_space: false` = the bootstrap completes a space that existed.
///   It may be one that another device set up and that is still syncing
///   here, so a holder keeps the role.
/// - A claim that fails does not fail the setup: with no holder the UI
///   offers the switch, but a space without its responder record would
///   leave every device waiting.
pub fn claim_at_setup(client: &Client, new_space: bool) {
    if !new_space {
        let holder = client
            .list_devices()
            .ok()
            .and_then(|r| r["active"][APP_SLUG].as_str().map(str::to_string));
        if let Some(peer) = holder {
            info!("election: the bao role stays with peer {peer}");
            return;
        }
    }
    match client.activate_device(APP_SLUG) {
        Ok(_) => info!("election: this device claims the bao role — bao is set up here"),
        Err(e) => warn!(
            "election: the setup could not claim the bao role ({e}) — pick this \
             device in Settings ▸ Agent ▸ Devices"
        ),
    }
}

/// Boot registration + initial verdict (ADR-015 §1/§4).
///
/// - 404 `request.not_found` (no such route) = server predates the
///   devices API → election disabled, gate true. Any other 404 is a
///   failure like the rest.
/// - 409 `device.pruned` = this device was pruned from the registry
///   (sticky tombstone) → PERMANENT standby, gate false: an
///   excommunicated device answering as the active bao is exactly the
///   split-brain the registry exists to prevent. Only a fresh
///   `any init` (new peer keys) re-registers.
/// - Any other failure is an error: the boot fails and the supervisor
///   retries it (ADR-006 §0). A device that cannot read who holds the
///   role never answers.
pub fn boot(client: &Client, version: &str) -> Result<Election> {
    let body = json!({"apps": {APP_SLUG: {"version": version}}});
    let put_reply = match client.upsert_self_device(&body) {
        Ok(r) => r,
        Err(e) if e.status == 404 && e.code == "request.not_found" => {
            info!("devices API unavailable (server predates SYN-165) — election disabled, this instance stays active");
            return Ok(Election::disabled());
        }
        Err(e) if e.code == PRUNED => {
            warn!(
                "election: this device was PRUNED from the devices registry — \
                 permanent standby (the agent will not answer here); \
                 a fresh `any init` (new peer keys) re-registers it"
            );
            return Ok(Election::pruned());
        }
        Err(e) => return Err(e).context("election: registering this device"),
    };
    let reply = client
        .list_devices()
        .context("election: reading the devices registry")?;
    let Some(peer) = self_peer_of(&reply, &put_reply) else {
        bail!("election: no self peer id in the /v1/devices replies");
    };
    let verdict = Verdict::of(&reply, &peer, APP_SLUG);
    info!("election: peer {peer} — {}", verdict.describe());
    Ok(Election {
        enabled: true,
        verdict,
        self_peer: Some(peer),
        pruned: false,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::testutil::StubTransport;

    fn dev(peer: &str, apps: Value) -> Value {
        json!({"id": peer, "name": "host", "os": "linux", "apps": apps})
    }

    fn reply(devices: Value, active: Value) -> Value {
        json!({"devices": devices, "active": active})
    }

    // --- the §2 rule ---

    #[test]
    fn only_the_named_winner_is_active() {
        let both = json!([dev("p1", json!({"bao": {}})), dev("p2", json!({"bao": {}}))]);
        let alone = json!([dev("p1", json!({"bao": {}}))]);
        for (r, active, winner) in [
            (reply(both.clone(), json!({"bao": "p1"})), true, Some("p1")),
            (reply(both.clone(), json!({"bao": "p2"})), false, Some("p2")),
            // no claim qualifies any more (the holder's row was deleted
            // and no older claim is left): nobody answers until a user
            // picks a device
            (reply(both, json!({})), false, None),
            // the only bao of the account waits for the user too
            (reply(alone.clone(), json!({})), false, None),
            // a list cut short must not make this device active
            (reply(alone, json!({"bao": "p2"})), false, Some("p2")),
            (json!({}), false, None),
        ] {
            let v = Verdict::of(&r, "p1", "bao");
            assert_eq!((v.active, v.winner.as_deref()), (active, winner), "{r}");
        }
    }

    #[test]
    fn a_newer_claim_for_the_same_winner_is_a_renewed_claim() {
        let v = |a: i64, b: i64, winner: &str| {
            let mut row_a = dev("p1", json!({"bao": {}}));
            row_a["activeClaims"] = json!({"bao": {"seq": a, "at": 1}});
            let mut row_b = dev("p2", json!({"bao": {}}));
            row_b["activeClaims"] = json!({"bao": {"seq": b, "at": 1}});
            let r = reply(json!([row_a, row_b]), json!({"bao": winner}));
            Verdict::of(&r, "p1", "bao")
        };
        let before = v(4, 3, "p1");
        assert_eq!(before.claim_seq, Some(4));
        // the same registry again: nothing renewed
        assert!(!v(4, 3, "p1").renewed(&before));
        // p1 is chosen again while it is already active
        assert!(v(5, 3, "p1").renewed(&before));
        // a newer claim for the OTHER device is a stand-down, not a renewal
        let lost = v(4, 5, "p2");
        assert!(!lost.active && !lost.renewed(&before));
        // coming back from standby is a takeover, not a renewal
        assert!(!v(6, 5, "p1").renewed(&lost));
        // no registry, no claim numbers: never renewed
        assert!(!Verdict::disabled().renewed(&Verdict::disabled()));
    }

    // --- self peer discovery ---

    #[test]
    fn self_peer_prefers_get_reply_then_put_row() {
        assert_eq!(
            self_peer_of(&json!({"self": "pG"}), &json!({"id": "pP"})),
            Some("pG".into())
        );
        assert_eq!(
            self_peer_of(&json!({}), &json!({"id": "pP"})),
            Some("pP".into())
        );
        assert_eq!(
            self_peer_of(&json!({}), &json!({"peerId": "pP2"})),
            Some("pP2".into())
        );
        assert_eq!(self_peer_of(&json!({}), &json!({})), None);
    }

    // --- boot + reconcile over the stub transport ---

    fn scripted(replies: &[(u16, Value)]) -> (Client, crate::testutil::CallLog) {
        let stub = StubTransport::new();
        for (s, v) in replies {
            stub.push(*s, v.clone());
        }
        let log = stub.log();
        (Client::with_transport(Box::new(stub)), log)
    }

    fn paths(log: &crate::testutil::CallLog) -> Vec<String> {
        let calls = log.lock().unwrap();
        calls.iter().map(|(m, p, _)| format!("{m} {p}")).collect()
    }

    #[test]
    fn boot_404_disables_election_and_stays_active() {
        let (c, log) = scripted(&[(
            404,
            json!({"error": {"code": "request.not_found", "message": "Not Found"}}),
        )]);
        let e = boot(&c, "0.1.0").unwrap();
        assert!(!e.enabled);
        assert!(e.verdict.active);
        assert_eq!(e.self_peer, None);
        assert_eq!(paths(&log), ["PUT /v1/devices/me"]);
    }

    #[test]
    fn boot_registers_and_reads_the_verdict() {
        let rows = json!([
            dev("me", json!({"bao": {}})),
            dev("mac", json!({"bao": {}}))
        ]);
        for (active, winner) in [
            (json!({"bao": "me"}), Some("me")),
            (json!({"bao": "mac"}), Some("mac")),
            (json!({}), None),
        ] {
            let (c, log) = scripted(&[
                (200, json!({"id": "me"})),
                (200, reply(rows.clone(), active)),
            ]);
            let e = boot(&c, "0.1.0").unwrap();
            assert!(e.enabled);
            assert_eq!(e.verdict.active, winner == Some("me"));
            assert_eq!(e.verdict.winner.as_deref(), winner); // the beat names it
            assert_eq!(e.self_peer.as_deref(), Some("me"));
            // no claim in any case, also with no holder at all
            assert_eq!(paths(&log), ["PUT /v1/devices/me", "GET /v1/devices"]);
            assert_eq!(
                log.lock().unwrap()[0].2,
                Some(json!({"apps": {"bao": {"version": "0.1.0"}}}))
            );
        }
    }

    #[test]
    fn boot_pruned_is_permanent_standby() {
        // an excommunicated device must NOT degrade to always-active
        let (c, log) = scripted(&[(
            409,
            json!({"error": {"code": "device.pruned", "message": "row tombstoned"}}),
        )]);
        let e = boot(&c, "0.1.0").unwrap();
        assert!(!e.enabled && e.pruned);
        assert!(!e.verdict.active); // gate FALSE, unlike 404
        assert_eq!(e.self_peer, None);
        assert_eq!(paths(&log).len(), 1);
    }

    #[test]
    fn boot_fails_when_the_registry_does_not_answer() {
        // never active on a guess: the supervisor retries the boot
        let newer = json!({"error": {"code": "sdk.crdt_version_newer", "message": "read-only"}});
        let other_404 = json!({"error": {"code": "space.not_found", "message": "gone"}});
        for replies in [
            vec![(409, newer)],
            vec![(404, other_404)],
            vec![(500, json!({}))],
            vec![(200, json!({"id": "me"})), (500, json!({}))],
            vec![(200, json!({})), (200, json!({}))], // no self peer id
        ] {
            let (c, _) = scripted(&replies);
            assert!(boot(&c, "0.1.0").is_err(), "{replies:?}");
        }
    }

    #[test]
    fn reconcile_reads_and_never_claims() {
        let r = reply(json!([dev("me", json!({"bao": {}}))]), json!({}));
        let (c, log) = scripted(&[(200, r)]);
        let v = reconcile(&c, "me", "bao").unwrap();
        assert!(!v.active);
        assert_eq!(v.winner, None);
        assert_eq!(paths(&log), ["GET /v1/devices"]);
    }

    #[test]
    fn reconcile_read_failure_keeps_last_state() {
        let (c, _) = scripted(&[(500, json!({}))]);
        assert_eq!(reconcile(&c, "me", "bao"), None);
    }

    #[test]
    fn setup_claims_for_this_device() {
        let (c, log) = scripted(&[(204, json!({}))]);
        claim_at_setup(&c, true);
        assert_eq!(paths(&log), ["POST /v1/devices/activate"]);
        assert_eq!(log.lock().unwrap()[0].2, Some(json!({"app": "bao"})));
        // a space that existed: a holder keeps the role …
        let held = reply(json!([]), json!({"bao": "mac"}));
        let (c, log) = scripted(&[(200, held)]);
        claim_at_setup(&c, false);
        assert_eq!(paths(&log), ["GET /v1/devices"]);
        // … and with no holder the setup claims
        let (c, log) = scripted(&[(200, reply(json!([]), json!({}))), (204, json!({}))]);
        claim_at_setup(&c, false);
        assert_eq!(paths(&log).last().unwrap(), "POST /v1/devices/activate");
    }

    #[test]
    fn verdict_describe_names_the_winner() {
        let of = |active: Value| Verdict::of(&reply(json!([]), active), "me", "bao").describe();
        assert_eq!(of(json!({"bao": "me"})), "ACTIVE");
        assert_eq!(
            of(json!({"bao": "mac"})),
            "standby (the active bao is peer mac)"
        );
        assert!(of(json!({})).starts_with("standby (no device holds the bao claim"));
    }
}
