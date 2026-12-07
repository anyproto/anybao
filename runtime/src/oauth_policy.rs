//! Host-enforced OAuth write policies (e.g. `google_drafts_only`).
//!
//! Provider descriptors in `oauth_providers.json` may name a `write_policy`.
//! When present, the broker enforces that policy on every HTTP effect carrying
//! a managed credential for that provider — before token refresh/injection —
//! and lets the policy observe successful responses (e.g. to track host-created
//! Calendar draft event IDs).

use crate::broker::EffectFailure;
use crate::oauth::OauthState;
use serde_json::{Map, Value};

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum WritePolicy {
    GoogleDraftsOnly,
}

fn write_blocked(message: impl Into<String>) -> EffectFailure {
    EffectFailure {
        type_: "oauth_write_blocked".into(),
        message: message.into(),
    }
}

fn has_method_override(headers: Option<&Map<String, Value>>) -> bool {
    headers.is_some_and(|h| {
        h.keys()
            .any(|k| k.eq_ignore_ascii_case("x-http-method-override"))
    })
}

fn has_encoded_path_trick(path: &str) -> bool {
    let lower = path.to_ascii_lowercase();
    lower.contains("%2f") || lower.contains("%2e") || lower.contains("%5c")
}

fn multipart_boundary(headers: Option<&Map<String, Value>>) -> Option<String> {
    let ct = headers?
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("content-type"))?
        .1
        .as_str()?;
    if !ct.to_ascii_lowercase().contains("multipart/mixed") {
        return None;
    }
    for param in ct.split(';').skip(1) {
        let trimmed = param.trim();
        if let Some((k, v)) = trimmed.split_once('=') {
            if k.trim().eq_ignore_ascii_case("boundary") {
                let val = v.trim().trim_matches('"').trim();
                if !val.is_empty() {
                    return Some(val.to_string());
                }
            }
        }
    }
    None
}

fn check_gmail_batch_get_only(
    headers: Option<&Map<String, Value>>,
    wire_body: Option<&[u8]>,
) -> Result<(), EffectFailure> {
    let boundary = multipart_boundary(headers).ok_or_else(|| {
        write_blocked("POST /batch/gmail/v1 requires Content-Type: multipart/mixed with boundary")
    })?;
    let bytes =
        wire_body.ok_or_else(|| write_blocked("POST /batch/gmail/v1 requires a multipart body"))?;
    let text = std::str::from_utf8(bytes)
        .map_err(|_| write_blocked("POST /batch/gmail/v1 body must be UTF-8"))?;
    let delim = format!("--{boundary}");
    let mut parts_iter = text.split(&delim);
    let _preamble = parts_iter.next();
    let mut part_count = 0usize;
    let mut saw_close = false;
    for raw_part in parts_iter {
        if raw_part.starts_with("--") {
            saw_close = true;
            break;
        }
        let part = raw_part.trim_start_matches("\r\n").trim_start_matches('\n');
        if part.is_empty() {
            return Err(write_blocked(
                "POST /batch/gmail/v1 contains an empty multipart part",
            ));
        }
        let (part_headers, inner_req) = part
            .split_once("\r\n\r\n")
            .or_else(|| part.split_once("\n\n"))
            .ok_or_else(|| {
                write_blocked("POST /batch/gmail/v1 sub-part is missing header separator")
            })?;
        if part_headers
            .to_ascii_lowercase()
            .contains("x-http-method-override")
        {
            return Err(write_blocked(
                "X-HTTP-Method-Override is blocked inside /batch/gmail/v1",
            ));
        }
        let inner_trimmed = inner_req.trim_start_matches(['\r', '\n']);
        let mut lines = inner_trimmed.lines();
        let req_line = lines
            .next()
            .map(str::trim)
            .filter(|l| !l.is_empty())
            .ok_or_else(|| {
                write_blocked("POST /batch/gmail/v1 sub-part is missing an HTTP request line")
            })?;
        if !req_line.starts_with("GET /gmail/v1/") {
            return Err(write_blocked(format!(
                "Gmail batch sub-requests are restricted to GET /gmail/v1/… (got {req_line:?})"
            )));
        }
        let req_lower = req_line.to_ascii_lowercase();
        if req_lower.contains("..")
            || req_lower.contains("%2e")
            || req_lower.contains("%2f")
            || req_lower.contains("%5c")
        {
            return Err(write_blocked(
                "Gmail batch sub-request contains disallowed path traversal characters",
            ));
        }
        for hdr_line in lines {
            if hdr_line.trim().is_empty() {
                break;
            }
            if hdr_line
                .to_ascii_lowercase()
                .contains("x-http-method-override")
            {
                return Err(write_blocked(
                    "X-HTTP-Method-Override is blocked inside /batch/gmail/v1",
                ));
            }
        }
        part_count += 1;
    }
    if !saw_close || part_count == 0 {
        return Err(write_blocked(
            "POST /batch/gmail/v1 must contain at least one GET /gmail/v1/… part and a closing boundary",
        ));
    }
    Ok(())
}

fn check_gmail_write(
    verb: &str,
    path: &str,
    headers: Option<&Map<String, Value>>,
    wire_body: Option<&[u8]>,
) -> Result<(), EffectFailure> {
    let trimmed = path.trim_matches('/');
    if verb == "POST" && trimmed == "batch/gmail/v1" {
        return check_gmail_batch_get_only(headers, wire_body);
    }
    let segs: Vec<&str> = trimmed.split('/').collect();
    match segs.as_slice() {
        ["gmail", "v1", "users", user, "drafts"] if !user.is_empty() && verb == "POST" => Ok(()),
        ["gmail", "v1", "users", user, "drafts", draft_id]
            if !user.is_empty()
                && !draft_id.is_empty()
                && !crate::oauth::percent_decode_path_segment(draft_id)
                    .eq_ignore_ascii_case("send")
                && matches!(verb, "PUT" | "DELETE") =>
        {
            Ok(())
        }
        _ => Err(write_blocked(format!(
            "Gmail writes are host-gated to drafts only — {verb} {path} is blocked"
        ))),
    }
}

fn check_calendar_query(parsed_url: &url::Url) -> Result<(), EffectFailure> {
    let mut saw_send_updates = false;
    for (k, v) in parsed_url.query_pairs() {
        if k == "sendUpdates" {
            saw_send_updates = true;
            if !v.eq_ignore_ascii_case("none") {
                return Err(write_blocked(
                    "Calendar draft events require sendUpdates=none (invite emails are blocked)",
                ));
            }
        } else if k == "sendNotifications" && !v.eq_ignore_ascii_case("false") {
            return Err(write_blocked(
                "Calendar draft events must not enable sendNotifications",
            ));
        }
    }
    if !saw_send_updates {
        return Err(write_blocked(
            "Calendar draft events require explicit ?sendUpdates=none",
        ));
    }
    Ok(())
}

fn check_calendar_body(verb: &str, wire_body: Option<&[u8]>) -> Result<(), EffectFailure> {
    let bytes = wire_body
        .ok_or_else(|| write_blocked("Calendar draft event mutation requires a JSON body"))?;
    let body: Value = serde_json::from_slice(bytes)
        .map_err(|_| write_blocked("Calendar draft event body must be valid JSON"))?;
    let obj = body
        .as_object()
        .ok_or_else(|| write_blocked("Calendar draft event body must be a JSON object"))?;
    if let Some(att) = obj.get("attendees") {
        let empty = att.is_null() || att.as_array().is_some_and(|a| a.is_empty());
        if !empty {
            return Err(write_blocked(
                "Calendar draft events cannot include attendees (external invites are blocked)",
            ));
        }
    }
    match verb {
        "POST" => {
            if obj.get("status").and_then(Value::as_str) != Some("tentative") {
                return Err(write_blocked(
                    "Creating a Calendar draft event requires status=\"tentative\"",
                ));
            }
        }
        "PATCH" | "PUT" => {
            if let Some(st) = obj.get("status") {
                if st.as_str() != Some("tentative") {
                    return Err(write_blocked(
                        "Updating a Calendar draft event cannot set status to anything other than \"tentative\"",
                    ));
                }
            }
        }
        _ => {}
    }
    Ok(())
}

fn check_google_drafts_only(
    state: &OauthState,
    handle: &str,
    verb: &str,
    parsed_url: &url::Url,
    headers: Option<&Map<String, Value>>,
    wire_body: Option<&[u8]>,
) -> Result<(), EffectFailure> {
    if has_method_override(headers) {
        return Err(write_blocked(
            "X-HTTP-Method-Override is not allowed on Google API requests",
        ));
    }
    if verb == "GET" || verb == "HEAD" {
        return Ok(());
    }
    let path = parsed_url.path();
    if has_encoded_path_trick(path) {
        return Err(write_blocked(
            "Google mutation path contains disallowed percent-encoded separators",
        ));
    }
    let host = parsed_url.host_str().unwrap_or("");
    if host.eq_ignore_ascii_case("gmail.googleapis.com") {
        return check_gmail_write(verb, path, headers, wire_body);
    }
    if host.eq_ignore_ascii_case("www.googleapis.com") {
        let segs: Vec<&str> = path.trim_matches('/').split('/').collect();
        return match segs.as_slice() {
            ["calendar", "v3", "calendars", cal_id, "events"]
                if !cal_id.is_empty() && verb == "POST" =>
            {
                check_calendar_query(parsed_url)?;
                check_calendar_body(verb, wire_body)
            }
            ["calendar", "v3", "calendars", cal_id, "events", event_id]
                if !cal_id.is_empty()
                    && !event_id.is_empty()
                    && matches!(verb, "PATCH" | "PUT" | "DELETE") =>
            {
                let decoded_event_id = crate::oauth::percent_decode_path_segment(event_id);
                if decoded_event_id.is_empty()
                    || matches!(
                        decoded_event_id.to_ascii_lowercase().as_str(),
                        "import" | "quickadd" | "watch"
                    )
                {
                    return Err(write_blocked(format!(
                        "Google writes are host-gated to Gmail/Calendar drafts only — {verb} {host}{path} is blocked"
                    )));
                }
                if !state.is_draft_event(handle, cal_id, &decoded_event_id) {
                    return Err(write_blocked(format!(
                        "Calendar event {event_id:?} was not created as a host-tracked draft — existing events cannot be modified or deleted"
                    )));
                }
                check_calendar_query(parsed_url)?;
                if verb == "DELETE" {
                    return Ok(());
                }
                check_calendar_body(verb, wire_body)
            }
            _ => Err(write_blocked(format!(
                "Google writes are host-gated to Gmail/Calendar drafts only — {verb} {host}{path} is blocked"
            ))),
        };
    }
    Err(write_blocked(format!(
        "Google writes are host-gated to Gmail/Calendar drafts only — {verb} {host}{path} is blocked"
    )))
}

/// Enforce the provider's configured `write_policy` (if any) before token
/// resolution/injection.
pub fn check_request(
    policy: WritePolicy,
    state: &OauthState,
    handle: &str,
    verb: &str,
    parsed_url: &url::Url,
    headers: Option<&Map<String, Value>>,
    wire_body: Option<&[u8]>,
) -> Result<(), EffectFailure> {
    match policy {
        WritePolicy::GoogleDraftsOnly => {
            check_google_drafts_only(state, handle, verb, parsed_url, headers, wire_body)
        }
    }
}

/// Observe a successful (< 300) HTTP response under a write policy (e.g.
/// recording host-created Calendar draft event IDs and pruning deleted ones).
pub fn note_response(
    policy: WritePolicy,
    state: &OauthState,
    handle: &str,
    verb: &str,
    parsed_url: &url::Url,
    status: u16,
    resp_body: &[u8],
) {
    if status >= 300 {
        return;
    }
    match policy {
        WritePolicy::GoogleDraftsOnly => {
            let host = parsed_url.host_str().unwrap_or("");
            if !host.eq_ignore_ascii_case("www.googleapis.com") {
                return;
            }
            let segs: Vec<&str> = parsed_url.path().trim_matches('/').split('/').collect();
            match (verb, segs.as_slice()) {
                ("POST", ["calendar", "v3", "calendars", cal_id, "events"])
                    if !cal_id.is_empty() =>
                {
                    if let Ok(v) = serde_json::from_slice::<Value>(resp_body) {
                        if let Some(id) = v
                            .get("id")
                            .and_then(Value::as_str)
                            .filter(|s| !s.is_empty())
                        {
                            state.record_draft_event(handle, cal_id, id);
                        }
                    }
                }
                ("DELETE", ["calendar", "v3", "calendars", cal_id, "events", event_id])
                    if !cal_id.is_empty() && !event_id.is_empty() =>
                {
                    let decoded_event_id = crate::oauth::percent_decode_path_segment(event_id);
                    if !decoded_event_id.is_empty() {
                        state.remove_draft_event(handle, cal_id, &decoded_event_id);
                    }
                }
                _ => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::oauth::{builtin_providers, OauthState};
    use serde_json::json;

    #[test]
    fn google_drafts_only_tracks_calendar_draft_ids_and_default_denies_other_hosts() {
        let state = OauthState::new(builtin_providers(), None);
        let handle = "connector.oauth.google.work";
        state.seed_meta(
            "connector.oauth.google.work.account",
            json!("alice+work@example.com"),
        );

        // 1. Existing untracked event cannot be patched or deleted
        let patch_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events/ev_existing?sendUpdates=none",
        )
        .unwrap();
        let patch_body = json!({"summary": "Hijacked", "status": "tentative"})
            .to_string()
            .into_bytes();
        let err = check_request(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "PATCH",
            &patch_url,
            None,
            Some(&patch_body),
        )
        .unwrap_err();
        assert_eq!(err.type_, "oauth_write_blocked");
        assert!(err.message.contains("host-tracked draft"));

        let del_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events/ev_existing?sendUpdates=none",
        )
        .unwrap();
        assert_eq!(
            check_request(
                WritePolicy::GoogleDraftsOnly,
                &state,
                handle,
                "DELETE",
                &del_url,
                None,
                None,
            )
            .unwrap_err()
            .type_,
            "oauth_write_blocked"
        );

        // Percent-encoded reserved endpoint names cannot slip past checks
        let encoded_gmail_send =
            url::Url::parse("https://gmail.googleapis.com/gmail/v1/users/me/drafts/%73end")
                .unwrap();
        assert_eq!(
            check_request(
                WritePolicy::GoogleDraftsOnly,
                &state,
                handle,
                "DELETE",
                &encoded_gmail_send,
                None,
                None,
            )
            .unwrap_err()
            .type_,
            "oauth_write_blocked"
        );
        let encoded_cal_import = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events/%69mport?sendUpdates=none",
        )
        .unwrap();
        assert_eq!(
            check_request(
                WritePolicy::GoogleDraftsOnly,
                &state,
                handle,
                "PATCH",
                &encoded_cal_import,
                None,
                Some(&patch_body),
            )
            .unwrap_err()
            .type_,
            "oauth_write_blocked"
        );

        // 2. Creating a tentative draft on "primary" records its event ID on 200 response
        let post_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events?sendUpdates=none",
        )
        .unwrap();
        let post_body = json!({"summary": "Draft", "status": "tentative"})
            .to_string()
            .into_bytes();
        check_request(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "POST",
            &post_url,
            None,
            Some(&post_body),
        )
        .unwrap();
        note_response(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "POST",
            &post_url,
            200,
            br#"{"id":"ev_draft_1","status":"tentative"}"#,
        );

        // 3. Now PATCH and DELETE succeed across "primary" and percent-encoded account email
        let draft_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events/ev_draft_1?sendUpdates=none",
        )
        .unwrap();
        let alias_patch_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/alice%2Bwork%40example.com/events/ev_draft_1?sendUpdates=none",
        )
        .unwrap();
        let alias_del_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/Alice+Work%40Example.com/events/ev_draft_1?sendUpdates=none",
        )
        .unwrap();
        check_request(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "PATCH",
            &alias_patch_url,
            None,
            Some(&patch_body),
        )
        .unwrap();
        // Another OAuth slot does NOT own ev_draft_1
        assert_eq!(
            check_request(
                WritePolicy::GoogleDraftsOnly,
                &state,
                "connector.oauth.google",
                "PATCH",
                &draft_url,
                None,
                Some(&patch_body),
            )
            .unwrap_err()
            .type_,
            "oauth_write_blocked"
        );
        // Another secondary calendar still does NOT match "primary"
        let other_cal_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/team%40group.calendar.google.com/events/ev_draft_1?sendUpdates=none",
        )
        .unwrap();
        assert_eq!(
            check_request(
                WritePolicy::GoogleDraftsOnly,
                &state,
                handle,
                "PATCH",
                &other_cal_url,
                None,
                Some(&patch_body),
            )
            .unwrap_err()
            .type_,
            "oauth_write_blocked"
        );
        check_request(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "DELETE",
            &alias_del_url,
            None,
            None,
        )
        .unwrap();

        // 4. After DELETE succeeds, ev_draft_1 is removed from tracked drafts
        note_response(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "DELETE",
            &alias_del_url,
            204,
            b"",
        );
        assert_eq!(
            check_request(
                WritePolicy::GoogleDraftsOnly,
                &state,
                handle,
                "PATCH",
                &draft_url,
                None,
                Some(&patch_body),
            )
            .unwrap_err()
            .type_,
            "oauth_write_blocked"
        );

        // 4b. Reverse alias direction: created under account email -> patched/deleted under "primary"
        let post_email_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/alice%2Bwork%40example.com/events?sendUpdates=none",
        )
        .unwrap();
        check_request(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "POST",
            &post_email_url,
            None,
            Some(&post_body),
        )
        .unwrap();
        note_response(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "POST",
            &post_email_url,
            200,
            br#"{"id":"ev_draft_2","status":"tentative"}"#,
        );
        let primary_ev2_url = url::Url::parse(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events/ev_draft_2?sendUpdates=none",
        )
        .unwrap();
        check_request(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "PATCH",
            &primary_ev2_url,
            None,
            Some(&patch_body),
        )
        .unwrap();
        check_request(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "DELETE",
            &primary_ev2_url,
            None,
            None,
        )
        .unwrap();
        note_response(
            WritePolicy::GoogleDraftsOnly,
            &state,
            handle,
            "DELETE",
            &primary_ev2_url,
            204,
            b"",
        );

        // 5. Mutations on Drive / Upload / Sheets / Meet are default-denied
        for bad_url in [
            "https://www.googleapis.com/drive/v3/files",
            "https://www.googleapis.com/upload/calendar/v3/calendars/primary/events",
            "https://sheets.googleapis.com/v4/spreadsheets",
            "https://meet.googleapis.com/v2/spaces",
        ] {
            let u = url::Url::parse(bad_url).unwrap();
            assert_eq!(
                check_request(
                    WritePolicy::GoogleDraftsOnly,
                    &state,
                    handle,
                    "POST",
                    &u,
                    None,
                    Some(b"{}"),
                )
                .unwrap_err()
                .type_,
                "oauth_write_blocked",
                "expected {bad_url} POST to be blocked"
            );
        }
    }
}
