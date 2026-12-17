//! The rows of one provider, and every fact that is read from them
//! (ADR-011 §14.5). One decision uses one `Rows`: the accounts, the
//! default and "connected" never come from different reads.

use crate::{OauthClient, Token, OAUTH_REF_PREFIX};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};

/// The handle of a provider: its ref, and the first slot of its accounts.
pub fn provider_handle(provider: &str) -> String {
    format!("{OAUTH_REF_PREFIX}{provider}")
}

/// The stored key of one grant (ADR-036 §4): the base grant keeps the
/// handle (`connector.oauth.<provider>`, ADR-011 §3), so a runtime older
/// than grants reads it and nothing else; another grant adds its name.
pub fn grant_key(handle: &str, grant: Option<&str>) -> String {
    match grant {
        Some(g) => format!("{handle}.{g}"),
        None => handle.to_string(),
    }
}

/// The row that holds the refresh token of a grant.
pub fn token_row(key: &str) -> String {
    format!("{key}.refresh")
}

/// The slot id of an address (ADR-011 §11.2): it derives from the
/// address alone, so two devices that connect two accounts write
/// different rows, and it fits a record id (an address does not).
pub fn slot_of(address: &str) -> String {
    hex::encode(Sha256::digest(address.to_lowercase().as_bytes()))[..16].to_string()
}

/// One account of a provider (ADR-011 §11.2): where its rows live.
#[derive(Debug, Clone, PartialEq)]
pub struct Account {
    /// The handle its rows hang from: `connector.oauth.<provider>` for
    /// the first slot (the rows from before §11, never moved), else
    /// `connector.oauth.<provider>:<slot>`.
    pub handle: String,
    /// None: the first slot of a provider that named no address.
    pub address: Option<String>,
}

impl Account {
    pub fn is_named(&self, address: &str) -> bool {
        self.address
            .as_deref()
            .is_some_and(|a| a.eq_ignore_ascii_case(address))
    }
}

/// What one read of the store found for a provider. A record can hold
/// both: the first slot has the seeded client in the values and the
/// client of its account in the metadata.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Rows {
    /// The secret values (never empty ones).
    pub values: BTreeMap<String, Token>,
    /// The metadata values (never null ones).
    pub meta: BTreeMap<String, Value>,
}

/// One row to write; None deletes it.
#[derive(Debug, Clone, PartialEq)]
pub enum Change {
    Value(String, Option<Token>),
    Meta(String, Option<Value>),
}

/// Rows to write in this order (ADR-011 §14.3). With `guard`, nothing is
/// written unless that row holds that token now: the store performs the
/// test and the write in one step.
#[derive(Debug, Clone, PartialEq)]
pub struct Write {
    pub guard: Option<(String, Token)>,
    pub changes: Vec<Change>,
}

impl Rows {
    pub fn apply(&mut self, change: &Change) {
        match change {
            Change::Value(k, Some(v)) => {
                self.values.insert(k.clone(), v.clone());
            }
            Change::Value(k, None) => {
                self.values.remove(k);
            }
            Change::Meta(k, Some(v)) => {
                self.meta.insert(k.clone(), v.clone());
            }
            Change::Meta(k, None) => {
                self.meta.remove(k);
            }
        }
    }

    /// The refresh token of a grant.
    pub fn token(&self, key: &str) -> Option<&Token> {
        self.values.get(&token_row(key))
    }

    pub fn meta_str(&self, key: &str) -> Option<&str> {
        self.meta
            .get(key)
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
    }

    /// The base grant of the account holds a token.
    pub fn is_connected(&self, account: &Account) -> bool {
        self.token(&account.handle).is_some()
    }

    /// The grants of an account that hold a token, the base grant (None)
    /// first.
    pub fn grants_of(&self, handle: &str) -> Vec<(Option<String>, Token)> {
        let base = self.token(handle).map(|t| (None, t.clone()));
        let prefix = format!("{handle}.");
        let others = self
            .values
            .range(prefix.clone()..)
            .take_while(|(k, _)| k.starts_with(&prefix))
            .filter_map(|(k, t)| {
                let grant = k.strip_prefix(&prefix)?.strip_suffix(".refresh")?;
                Some((Some(grant.to_string()), t.clone()))
            });
        base.into_iter().chain(others).collect()
    }

    /// Every known account: one that has an account row or a token row
    /// (ADR-011 §14.5). The first slot first, the rest by address.
    pub fn accounts(&self, provider: &str) -> Vec<Account> {
        let first = provider_handle(provider);
        let marks = self
            .meta
            .keys()
            .filter(|k| k.ends_with(".account"))
            .chain(self.values.keys().filter(|k| k.ends_with(".refresh")));
        let handles: BTreeSet<String> = marks
            .filter_map(|k| {
                let rest = k.strip_prefix(&first)?;
                match rest.strip_prefix(':') {
                    Some(slot) => Some(format!("{first}:{}", slot.split('.').next()?)),
                    // else the rows of a provider with a longer name
                    None => rest.starts_with('.').then(|| first.clone()),
                }
            })
            .collect();
        let mut out: Vec<Account> = handles
            .into_iter()
            .map(|handle| Account {
                address: self
                    .meta_str(&format!("{handle}.account"))
                    .map(str::to_string),
                handle,
            })
            .collect();
        // the order of the slot ids means nothing to a reader
        out.sort_by_key(|a| {
            (
                a.handle != first,
                a.address.as_deref().map(str::to_lowercase),
            )
        });
        out
    }

    /// The account of an address: the first slot when it is the account
    /// of the rows from before ADR-011 §11, else the slot of the address.
    /// Two devices can leave one address in both (§14.8): then the one
    /// that is connected.
    pub fn account_of(&self, provider: &str, address: &str) -> Account {
        let first = provider_handle(provider);
        let slot = format!("{first}:{}", slot_of(address));
        let is_first = self
            .meta_str(&format!("{first}.account"))
            .is_some_and(|a| a.eq_ignore_ascii_case(address));
        let only_slot = self.token(&first).is_none() && self.token(&slot).is_some();
        Account {
            handle: if is_first && !only_slot { first } else { slot },
            address: Some(address.to_string()),
        }
    }

    /// The account a request means (ADR-011 §11.1, §11.3, §14.5). With
    /// an address: its rows, connected or not. With none: the default
    /// row, else the first slot, else the only account — each one only
    /// when it is connected. When no account is connected, the one whose
    /// miss is worth naming. Err: the connected accounts the caller must
    /// choose from.
    pub fn resolve(&self, provider: &str, account: Option<&str>) -> Result<Account, Vec<Account>> {
        if let Some(address) = account {
            return Ok(self.account_of(provider, &address.to_lowercase()));
        }
        let first = provider_handle(provider);
        let known = self.accounts(provider);
        let default = self.meta_str(&format!("{first}.default"));
        let pick = |from: &[Account]| -> Option<Account> {
            default
                .and_then(|d| from.iter().find(|a| a.is_named(d)))
                .or_else(|| from.iter().find(|a| a.handle == first))
                .or(match from {
                    [only] => Some(only),
                    _ => None,
                })
                .cloned()
        };
        let connected: Vec<Account> = known
            .iter()
            .filter(|a| self.is_connected(a))
            .cloned()
            .collect();
        if connected.is_empty() {
            return Ok(pick(&known).unwrap_or(Account {
                handle: first,
                address: None,
            }));
        }
        pick(&connected).ok_or(connected)
    }

    /// The account `oauth.disconnect` with no `account` means: the only
    /// one that holds a token of any grant; with none, the only known
    /// one. Err: the host does not guess which one to end.
    pub fn only_account(&self, provider: &str) -> Result<Account, Vec<Account>> {
        let known = self.accounts(provider);
        let mut holders: Vec<Account> = known
            .iter()
            .filter(|a| !self.grants_of(&a.handle).is_empty())
            .cloned()
            .collect();
        if holders.is_empty() {
            holders = known;
        }
        match holders.len() {
            0 => Ok(Account {
                handle: provider_handle(provider),
                address: None,
            }),
            1 => Ok(holders.remove(0)),
            _ => Err(holders),
        }
    }

    /// The seeded client (ADR-011 §13.1): the self-hosted override, in
    /// the secret rows of the provider.
    pub fn seeded_client(&self, provider: &str) -> Option<OauthClient> {
        let handle = provider_handle(provider);
        Some(OauthClient {
            id: self
                .values
                .get(&format!("{handle}.client_id"))?
                .expose()
                .to_string(),
            secret: self
                .values
                .get(&format!("{handle}.client_secret"))
                .map(|t| t.expose().to_string())
                .unwrap_or_default(),
        })
    }

    /// The client of an account (ADR-011 §13.1): the pair in its slot,
    /// else the seeded client. Every grant of the account refreshes
    /// with it (§13.4).
    pub fn client_of(&self, provider: &str, account: &Account) -> Option<OauthClient> {
        match self.meta_str(&format!("{}.client_id", account.handle)) {
            Some(id) => Some(OauthClient {
                id: id.to_string(),
                secret: self
                    .meta_str(&format!("{}.client_secret", account.handle))
                    .unwrap_or_default()
                    .to_string(),
            }),
            None => self.seeded_client(provider),
        }
    }

    /// The account has a client, and it is not `client`.
    pub fn on_another_client(
        &self,
        provider: &str,
        account: &Account,
        client: &OauthClient,
    ) -> bool {
        self.client_of(provider, account)
            .is_some_and(|own| own.id != client.id)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn rows(values: &[(&str, &str)], meta: &[(&str, &str)]) -> Rows {
        Rows {
            values: values
                .iter()
                .map(|(k, v)| (format!("connector.oauth.p{k}"), Token::new(*v)))
                .collect(),
            meta: meta
                .iter()
                .map(|(k, v)| (format!("connector.oauth.p{k}"), json!(v)))
                .collect(),
        }
    }

    #[test]
    fn accounts_come_from_account_rows_and_token_rows() {
        let r = rows(
            &[
                (".refresh", "t0"),
                (":aa.drafts.refresh", "t1"),
                // another provider whose name starts the same
                ("2.refresh", "other"),
                (".client_id", "cid"),
            ],
            &[(":bb.account", "B@x"), (":aa.account", "a@x")],
        );
        let got: Vec<_> = r
            .accounts("p")
            .into_iter()
            .map(|a| (a.handle, a.address))
            .collect();
        assert_eq!(
            got,
            [
                ("connector.oauth.p".to_string(), None),
                ("connector.oauth.p:aa".into(), Some("a@x".to_string())),
                ("connector.oauth.p:bb".into(), Some("B@x".into())),
            ]
        );
        assert_eq!(
            r.grants_of("connector.oauth.p:aa"),
            [(Some("drafts".to_string()), Token::new("t1"))]
        );
        assert!(Rows::default().accounts("p").is_empty());
    }

    #[test]
    fn a_default_that_holds_no_token_resolves_nothing() {
        let mut r = rows(
            &[(":bb.refresh", "t")],
            &[
                (".default", "a@x"),
                (":aa.account", "a@x"),
                (":bb.account", "b@x"),
            ],
        );
        assert_eq!(r.resolve("p", None).unwrap().handle, "connector.oauth.p:bb");
        // nothing is connected: the miss names the default account
        r.values.clear();
        assert_eq!(r.resolve("p", None).unwrap().handle, "connector.oauth.p:aa");
        // two are connected, and the default is neither
        r = rows(
            &[(":bb.refresh", "t"), (":cc.refresh", "t")],
            &[(".default", "a@x"), (":aa.account", "a@x")],
        );
        assert_eq!(r.resolve("p", None).unwrap_err().len(), 2);
    }

    #[test]
    fn an_address_in_two_slots_is_the_connected_one() {
        let slot = format!(":{}", slot_of("a@x"));
        let mut r = rows(&[(&format!("{slot}.refresh"), "t")], &[(".account", "a@x")]);
        assert_eq!(
            r.account_of("p", "a@x").handle,
            format!("connector.oauth.p{slot}")
        );
        r.values.clear();
        assert_eq!(r.account_of("p", "a@x").handle, "connector.oauth.p");
    }

    #[test]
    fn a_token_is_not_printed() {
        let r = rows(&[(".refresh", "sesame")], &[]);
        assert!(!format!("{r:?}").contains("sesame"));
    }
}
