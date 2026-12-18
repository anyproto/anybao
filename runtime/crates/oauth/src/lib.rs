//! The pure OAuth core of anyrt (ADR-011 §14, ADR-038): what the rows of
//! a provider mean (`rows`), and the state machine that owns the order
//! of every read, write and provider request (`machine`). No I/O, no
//! clock, no lock, no thread.

pub mod machine;
pub mod rows;
#[cfg(test)]
mod world;

use std::collections::BTreeMap;

/// Managed refs live under this namespace; the suffix is the provider
/// handle, dotted sub-refs are its stored pieces (ADR-011 §3).
pub const OAUTH_REF_PREFIX: &str = "connector.oauth.";

/// A value that must not be printed: a token or an authorization code.
/// Its debug form holds no part of it, so a failed property test or a
/// log line is safe to keep (ADR-011 §9).
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord)]
pub struct Token(String);

impl Token {
    pub fn new(value: impl Into<String>) -> Self {
        Token(value.into())
    }

    /// The value itself: for the request or the row that carries it.
    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl std::fmt::Debug for Token {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Token(..)")
    }
}

#[derive(Debug, Clone, serde::Deserialize)]
pub struct ProviderDescriptor {
    pub authorize_url: String,
    pub token_url: String,
    #[serde(default)]
    pub revoke_url: String,
    #[serde(default)]
    pub auth_params: BTreeMap<String, String>,
    #[serde(default)]
    pub default_scopes: Vec<String>,
    #[serde(default)]
    pub rotates_refresh_token: bool,
    #[serde(default = "client_auth_default")]
    pub client_auth: String,
    /// The scopes that make the provider name the account in the token
    /// response. The host adds them to the scopes of a declared grant
    /// (ADR-036 §4).
    #[serde(default)]
    pub identity_scopes: Vec<String>,
    /// The authorize parameter that preselects an account. A consent
    /// for a second grant sends the connected address in it.
    #[serde(default)]
    pub login_hint_param: String,
    /// The revoke endpoint ends one token, not every grant the user gave
    /// the project (ADR-036 §4). False: only a disconnect of the whole
    /// account revokes (ADR-011 §14.4).
    #[serde(default)]
    pub revoke_is_per_token: bool,
}

fn client_auth_default() -> String {
    "post_body".into()
}

/// One OAuth client (ADR-011 §13.1). The id names it: the same id with
/// another secret is the same client with a rotated secret. The secret
/// of a public client proves nothing (§3).
#[derive(Debug, Clone, PartialEq)]
pub struct OauthClient {
    pub id: String,
    pub secret: String,
}

/// A typed failure of a call: the effect's error type and its message.
#[derive(Debug, Clone, PartialEq)]
pub struct Failure {
    pub kind: String,
    pub message: String,
}

pub(crate) fn fail(kind: &str, message: impl Into<String>) -> Failure {
    Failure {
        kind: kind.into(),
        message: message.into(),
    }
}

/// Why tokens end (ADR-011 §14.4).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Ending {
    /// The user disconnects the whole account.
    Account,
    /// The user disconnects one grant that is not the base grant.
    Grant,
    /// A reconnect replaced the client of the account (§13.5).
    Replaced,
    /// No row ever held the token.
    NeverStored,
}

/// The tokens to send to the revoke endpoint (ADR-011 §14.4): the one
/// place that decides a revoke. A revoke that reaches the whole project
/// (Google) is sent in one case only: the user disconnects the account.
/// In every other case it would end the grants the user keeps.
pub fn revoke_plan(desc: &ProviderDescriptor, why: Ending, tokens: &[Token]) -> Vec<Token> {
    let count = if desc.revoke_url.is_empty() {
        0
    } else if desc.revoke_is_per_token {
        tokens.len()
    } else if why == Ending::Account {
        1
    } else {
        0
    };
    tokens.iter().take(count).cloned().collect()
}
