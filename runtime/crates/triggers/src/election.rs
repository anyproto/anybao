//! The election rule of one device (ADR-015 §2/§3): what a registry
//! reply says about this device, and what a change of that verdict
//! asks for. Pure, so the Quint model's replay runs this code
//! (ADR-037 §3); `anyrt::election` does the reads.

use serde_json::Value;

/// What a new verdict asks of the device, against the one before it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Flip {
    /// standby → active: `Event::Takeover`
    Takeover,
    /// active → active under a newer claim: `Event::Takeover` again
    Renewed,
    /// active → standby: `Event::StandDown`
    StandDown,
    /// nothing to do; the winner another device sees may have moved
    None,
}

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

    /// What the device does when a poll moves it from `last` to this
    /// verdict (ADR-015 §3).
    pub fn flip_from(&self, last: &Verdict) -> Flip {
        match (self.active, last.active) {
            (true, false) => Flip::Takeover,
            (true, true) if self.renewed(last) => Flip::Renewed,
            (false, true) => Flip::StandDown,
            _ => Flip::None,
        }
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

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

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
        assert_eq!(v(4, 3, "p1").flip_from(&before), Flip::None);
        assert_eq!(v(5, 3, "p1").flip_from(&before), Flip::Renewed);
        assert_eq!(lost.flip_from(&before), Flip::StandDown);
        assert_eq!(v(4, 6, "p2").flip_from(&lost), Flip::None);
        assert_eq!(v(6, 5, "p1").flip_from(&lost), Flip::Takeover);
        assert!(!lost.active && !lost.renewed(&before));
        // coming back from standby is a takeover, not a renewal
        assert!(!v(6, 5, "p1").renewed(&lost));
        // no registry, no claim numbers: never renewed
        assert!(!Verdict::disabled().renewed(&Verdict::disabled()));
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
