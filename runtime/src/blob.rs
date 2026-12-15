//! The blob directory (ADR-026 §1/§2): bytes as handles. A raw blob
//! is a file at `<traces_dir>/blobs/<hex>` named by the sha256 of its
//! bytes, written once (temp + rename, idempotent by name) and
//! referenced from trace records, cell values and effect payloads by
//! `{"__blob": "sha256:<hex>", "bytes": n, "mime": "<media type>"}`.
//! A ref WITHOUT `mime` is the other shape — a spilled canonical-JSON
//! text in the store's text-blob place (ADR-001 §7, ADR-023 §4). The
//! guest never sees a path; the host never sees the guest hold bytes
//! it did not ask for.

use crate::retention;
use anyhow::Context;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::{SystemTime, UNIX_EPOCH};

/// A text spill larger than one local-store request (ADR-023 §4:
/// 700 KB canonical) is written raw, `mime: application/json`.
pub const RAW_TEXT_CUTOFF: usize = 700 * 1024;
/// The media type an oversize text spill carries — the one raw kind
/// readers re-hydrate like a text spill (ADR-026 §2).
pub const JSON_MIME: &str = "application/json";

/// One step at a time on a blob's name: a writer's "there, renew it" or
/// rename, the sweep's "old, unlink it" (ADR-023 §6 — the delete tests
/// the age in the same step).
static NAMES: Mutex<()> = Mutex::new(());

fn names() -> MutexGuard<'static, ()> {
    NAMES.lock().unwrap_or_else(PoisonError::into_inner)
}

/// A file's mtime in epoch seconds.
fn stored_at(meta: &fs::Metadata) -> Option<f64> {
    let since = meta.modified().ok()?.duration_since(UNIX_EPOCH).ok()?;
    Some(since.as_secs_f64())
}

/// A blob file's name: the bare hex of a sha256.
fn is_hex_name(name: &str) -> bool {
    name.len() == 64 && name.bytes().all(|b| b.is_ascii_hexdigit())
}

/// Unlink a file that is past the grace period; `false` = it is new, or
/// gone already.
fn unlink_old(path: &Path, now: f64, grace: f64) -> std::io::Result<bool> {
    let _step = names();
    let gone = |e: std::io::Error| match e.kind() {
        std::io::ErrorKind::NotFound => Ok(false),
        _ => Err(e),
    };
    let meta = match fs::metadata(path) {
        Ok(meta) => meta,
        Err(e) => return gone(e),
    };
    if !stored_at(&meta).is_some_and(|at| retention::past_grace(Some(at), now, grace)) {
        return Ok(false);
    }
    fs::remove_file(path).map(|()| true).or_else(gone)
}

fn touch(path: &Path) -> std::io::Result<()> {
    fs::File::options()
        .write(true)
        .open(path)?
        .set_modified(SystemTime::now())
}

pub fn hash_of(bytes: &[u8]) -> String {
    let mut h = Sha256::new();
    h.update(bytes);
    format!("sha256:{}", hex::encode(h.finalize()))
}

/// The raw ref shape (ADR-026 §1).
pub fn raw_ref(hash: &str, bytes: usize, mime: &str) -> Value {
    json!({"__blob": hash, "bytes": bytes, "mime": mime})
}

/// `{__blob, bytes, mime}` — bytes in the directory. An optional
/// `encoding: "data-uri"` asks the wire expansion (ADR-026 §3) for the
/// `data:<mime>;base64,…` form instead of bare base64.
pub fn is_raw_ref(v: &Value) -> bool {
    v.as_object().is_some_and(|m| {
        (m.len() == 3 || (m.len() == 4 && m.get("encoding") == Some(&json!("data-uri"))))
            && m.get("__blob").is_some_and(Value::is_string)
            && m.get("bytes").is_some_and(Value::is_number)
            && m.get("mime").is_some_and(Value::is_string)
    })
}

/// Every raw ref's hash anywhere inside `v` (input/output slots carry
/// them nested: an http body, a File part's `data`, a request body).
pub fn collect_raw_refs(v: &Value, out: &mut Vec<String>) {
    match v {
        Value::Object(m) => {
            if is_raw_ref(v) {
                if let Some(h) = m["__blob"].as_str() {
                    out.push(h.to_string());
                }
                return;
            }
            for x in m.values() {
                collect_raw_refs(x, out);
            }
        }
        Value::Array(a) => {
            for x in a {
                collect_raw_refs(x, out);
            }
        }
        _ => {}
    }
}

/// The directory. Cloned freely (a path); every operation opens the
/// file it needs.
#[derive(Debug, Clone)]
pub struct BlobDir {
    dir: PathBuf,
}

impl BlobDir {
    /// `<traces_dir>/blobs` for a READER (`trace show/blob`): nothing is
    /// created, a missing directory is a miss on every hash.
    pub fn new(traces_dir: &Path) -> Self {
        BlobDir {
            dir: traces_dir.join("blobs"),
        }
    }

    /// `<traces_dir>/blobs` for a WRITER (serve, `run`): the directory
    /// is created here, up front, so an unwritable location fails the
    /// boot with its path instead of a per-blob warning that reads back
    /// as `blob_missing` minutes later (ADR-026 §1). A relative
    /// `traces_dir` resolves against the cwd at this point.
    pub fn create(traces_dir: &Path) -> anyhow::Result<Self> {
        let dir = std::env::current_dir()
            .unwrap_or_default()
            .join(traces_dir)
            .join("blobs");
        fs::create_dir_all(&dir)
            .with_context(|| format!("creating the blob directory {}", dir.display()))?;
        Ok(BlobDir { dir })
    }

    pub fn dir(&self) -> &Path {
        &self.dir
    }

    /// `sha256:<hex>` or bare `<hex>` → the file; a hash that is not
    /// hex is refused (the guest hands hashes in — no path can ride
    /// in one). Reads treat a malformed hash as a miss.
    pub fn path_of(&self, hash: &str) -> anyhow::Result<PathBuf> {
        let hex = hash.strip_prefix("sha256:").unwrap_or(hash);
        anyhow::ensure!(
            hex.len() == 64 && hex.bytes().all(|b| b.is_ascii_hexdigit()),
            "not a blob hash: {hash:?}"
        );
        Ok(self.dir.join(hex))
    }

    /// Write `bytes` and return the raw ref. Idempotent: a file of that
    /// hash with the right size is the same bytes — its mtime is renewed
    /// so the sweep's grace period covers the new use (ADR-026 §6). A
    /// file of another size is damaged and is written again.
    pub fn put(&self, bytes: &[u8], mime: &str) -> anyhow::Result<Value> {
        let hash = hash_of(bytes);
        let path = self.path_of(&hash)?;
        let len = bytes.len() as u64;
        let (found, renewed) = {
            let _step = names();
            let found = fs::metadata(&path).ok().map(|m| m.len());
            (found, found == Some(len) && touch(&path).is_ok())
        };
        if !renewed {
            if let Some(n) = found.filter(|n| *n != len) {
                tracing::warn!("blob {hash}: the file holds {n} of {len} bytes; written again");
            }
            self.write(&hash, &path, bytes)?;
            tracing::info!("blob stored: {hash}, {len} bytes, {mime}");
        }
        Ok(raw_ref(&hash, bytes.len(), mime))
    }

    /// Temp file + rename. The temp name is unique per write: two
    /// threads that store the same bytes never share a file.
    fn write(&self, hash: &str, path: &Path, bytes: &[u8]) -> anyhow::Result<()> {
        use std::sync::atomic::{AtomicU64, Ordering};
        static WRITES: AtomicU64 = AtomicU64::new(0);
        fs::create_dir_all(&self.dir).context("creating the blob directory")?;
        let tmp = self.dir.join(format!(
            ".{}.{}.{}.tmp",
            &hash[7..],
            std::process::id(),
            WRITES.fetch_add(1, Ordering::Relaxed)
        ));
        let written = fs::File::create(&tmp)
            .and_then(|mut f| {
                f.write_all(bytes)?;
                f.sync_all()
            })
            .context("writing the blob file")
            .and_then(|()| {
                let _step = names();
                fs::rename(&tmp, path).context("naming the blob file")
            });
        if written.is_err() {
            let _ = fs::remove_file(&tmp);
            // another writer of the same hash can hold the name (a rename
            // over an open file fails on Windows): its bytes are ours
            if fs::metadata(path).is_ok_and(|m| m.len() == bytes.len() as u64) {
                return Ok(());
            }
        }
        written
    }

    /// A file on disk into the directory without holding it in memory
    /// (ADR-026 §4, the `fs.read(encoding="blob")` leg): hashed in one
    /// streamed pass, then copied (temp + rename) unless the hash is
    /// already present. Returns the raw ref.
    pub fn put_path(&self, src: &Path, mime: &str) -> anyhow::Result<Value> {
        use std::io::Read;
        let mut f = fs::File::open(src)?;
        let mut h = Sha256::new();
        let mut buf = vec![0u8; 1 << 16];
        let mut size = 0usize;
        loop {
            let n = f.read(&mut buf)?;
            if n == 0 {
                break;
            }
            h.update(&buf[..n]);
            size += n;
        }
        let hash = format!("sha256:{}", hex::encode(h.finalize()));
        let path = self.path_of(&hash)?;
        if !path.exists() {
            fs::create_dir_all(&self.dir)?;
            let tmp = self
                .dir
                .join(format!(".{}.{}.tmp", &hash[7..], std::process::id()));
            fs::copy(src, &tmp)?;
            fs::rename(&tmp, &path)?;
        }
        Ok(raw_ref(&hash, size, mime))
    }

    /// The bytes behind `hash` streamed into `dst` (the
    /// `fs.write(path, blob)` leg): `None` when the hash is not in the
    /// directory. Returns the byte count.
    pub fn copy_to(&self, hash: &str, dst: &mut impl Write) -> anyhow::Result<Option<u64>> {
        let Ok(path) = self.path_of(hash) else {
            return Ok(None);
        };
        let mut f = match fs::File::open(&path) {
            Ok(f) => f,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(e) => return Err(e.into()),
        };
        Ok(Some(std::io::copy(&mut f, dst)?))
    }

    pub fn exists(&self, hash: &str) -> bool {
        self.path_of(hash).map(|p| p.exists()).unwrap_or(false)
    }

    pub fn size(&self, hash: &str) -> anyhow::Result<Option<u64>> {
        let Ok(path) = self.path_of(hash) else {
            return Ok(None);
        };
        match fs::metadata(&path) {
            Ok(m) => Ok(Some(m.len())),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(e) => Err(e.into()),
        }
    }

    /// The whole file; `None` when the hash is not in the directory.
    pub fn read(&self, hash: &str) -> anyhow::Result<Option<Vec<u8>>> {
        let Ok(path) = self.path_of(hash) else {
            return Ok(None);
        };
        match fs::read(&path) {
            Ok(b) => Ok(Some(b)),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(e) => Err(e.into()),
        }
    }

    /// `length` bytes from `offset` (clamped to the file).
    pub fn read_range(
        &self,
        hash: &str,
        offset: u64,
        length: u64,
    ) -> anyhow::Result<Option<Vec<u8>>> {
        use std::io::{Read, Seek, SeekFrom};
        let Ok(path) = self.path_of(hash) else {
            return Ok(None);
        };
        let mut f = match fs::File::open(&path) {
            Ok(f) => f,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(e) => return Err(e.into()),
        };
        f.seek(SeekFrom::Start(offset))?;
        let mut out = Vec::new();
        f.take(length).read_to_end(&mut out)?;
        Ok(Some(out))
    }

    /// The oversize-text-spill read: the file as UTF-8.
    pub fn read_string(&self, hash: &str) -> anyhow::Result<Option<String>> {
        Ok(self
            .read(hash)?
            .map(|b| String::from_utf8_lossy(&b).into_owned()))
    }

    /// Every hash in the directory (`sha256:` form), for the retention
    /// sweep (ADR-026 §6).
    pub fn list(&self) -> anyhow::Result<Vec<String>> {
        let rd = match fs::read_dir(&self.dir) {
            Ok(rd) => rd,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
            Err(e) => return Err(e.into()),
        };
        let mut out = Vec::new();
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            if is_hex_name(&name) {
                out.push(format!("sha256:{name}"));
            }
        }
        out.sort();
        Ok(out)
    }

    /// Every blob with its mtime, for the retention sweep (ADR-023 §6,
    /// `retention::Sweep`). A file whose mtime cannot be read is left
    /// out: it stays.
    pub fn stored(&self) -> anyhow::Result<Vec<(String, Option<f64>)>> {
        Ok(self
            .list()?
            .into_iter()
            .filter_map(|hash| {
                let meta = fs::metadata(self.path_of(&hash).ok()?).ok()?;
                Some((hash, Some(stored_at(&meta)?)))
            })
            .collect())
    }

    /// Unlink those of `hashes` that are past the grace period at `now`;
    /// the age is read in the same step as the unlink. A file that
    /// cannot be removed is a warning, never the end of the sweep.
    /// Returns the number removed.
    pub fn remove_old(&self, hashes: &[String], now: f64, grace: f64) -> u64 {
        let mut n = 0;
        for hash in hashes {
            match self.path_of(hash).map(|p| unlink_old(&p, now, grace)) {
                Ok(Ok(true)) => {
                    tracing::info!("blob swept: {hash}, no stored record names it");
                    n += 1;
                }
                Ok(Ok(false)) => {}
                Ok(Err(e)) => tracing::warn!("blob sweep: {hash} stays: {e}"),
                Err(e) => tracing::warn!("blob sweep: {hash} stays: {e}"),
            }
        }
        n
    }

    /// Temp files that a crash left behind, by the same age.
    pub fn remove_old_temps(&self, now: f64, grace: f64) -> anyhow::Result<()> {
        let rd = match fs::read_dir(&self.dir) {
            Ok(rd) => rd,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
            Err(e) => return Err(e.into()),
        };
        for e in rd.flatten() {
            let name = e.file_name().to_string_lossy().into_owned();
            if name.starts_with('.') && name.ends_with(".tmp") {
                if let Err(e) = unlink_old(&e.path(), now, grace) {
                    tracing::warn!("blob sweep: {name} stays: {e}");
                }
            }
        }
        Ok(())
    }

    pub fn remove(&self, hash: &str) -> anyhow::Result<()> {
        let path = self.path_of(hash)?;
        match fs::remove_file(&path) {
            Ok(()) => Ok(()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
            Err(e) => Err(e.into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn put_is_idempotent_and_content_addressed() {
        let dir = tempfile::tempdir().unwrap();
        let store = BlobDir::new(dir.path());
        let r1 = store.put(b"hello", "text/plain").unwrap();
        let r2 = store.put(b"hello", "image/png").unwrap();
        assert_eq!(r1["__blob"], r2["__blob"]);
        assert_eq!(r1["bytes"], json!(5));
        assert_eq!(r2["mime"], json!("image/png"));
        assert!(is_raw_ref(&r1));
        assert_eq!(store.list().unwrap().len(), 1);
        let h = r1["__blob"].as_str().unwrap();
        assert_eq!(store.read(h).unwrap().unwrap(), b"hello");
        assert_eq!(store.read_range(h, 1, 3).unwrap().unwrap(), b"ell");
        assert_eq!(store.size(h).unwrap(), Some(5));
        store.remove(h).unwrap();
        assert!(store.read(h).unwrap().is_none());
        assert!(store.path_of("../etc/passwd").is_err());
    }

    fn make_old(path: &Path) {
        let by = std::time::Duration::from_secs_f64(retention::GRACE_S * 2.0);
        let f = fs::File::options().write(true).open(path).unwrap();
        f.set_modified(SystemTime::now() - by).unwrap();
    }

    /// ADR-026 §6: the delete tests the age itself. A new file stays,
    /// also when the sweep listed it as old and a run stored the same
    /// bytes again before the delete.
    #[test]
    fn the_delete_leaves_a_new_file() {
        let dir = tempfile::tempdir().unwrap();
        let store = BlobDir::new(dir.path());
        let now = stored_at(&fs::metadata(dir.path()).unwrap()).unwrap();
        let r = store.put(b"photo", "image/jpeg").unwrap();
        let hashes = [r["__blob"].as_str().unwrap().to_string()];
        let path = store.path_of(&hashes[0]).unwrap();
        let tmp = store.dir().join(".left.1.0.tmp");
        fs::write(&tmp, b"half").unwrap();
        store.remove_old_temps(now, retention::GRACE_S).unwrap();
        assert_eq!(store.remove_old(&hashes, now, retention::GRACE_S), 0);
        assert!(path.exists() && tmp.exists());

        make_old(&path);
        let at = store.stored().unwrap()[0].1;
        assert!(retention::past_grace(at, now, retention::GRACE_S));
        store.put(b"photo", "image/jpeg").unwrap();
        assert_eq!(store.remove_old(&hashes, now, retention::GRACE_S), 0);
        assert!(path.exists());

        make_old(&path);
        make_old(&tmp);
        store.remove_old_temps(now, retention::GRACE_S).unwrap();
        assert_eq!(store.remove_old(&hashes, now, retention::GRACE_S), 1);
        assert!(!path.exists() && !tmp.exists());
        // gone already is no fault
        assert_eq!(store.remove_old(&hashes, now, retention::GRACE_S), 0);
    }

    #[test]
    fn put_repairs_a_damaged_file() {
        let dir = tempfile::tempdir().unwrap();
        let store = BlobDir::new(dir.path());
        let r = store.put(b"whole", "text/plain").unwrap();
        let hash = r["__blob"].as_str().unwrap();
        fs::write(store.path_of(hash).unwrap(), b"").unwrap();
        store.put(b"whole", "text/plain").unwrap();
        assert_eq!(store.read(hash).unwrap().unwrap(), b"whole");
    }

    #[test]
    fn parallel_puts_of_the_same_bytes_all_succeed() {
        let dir = tempfile::tempdir().unwrap();
        let store = BlobDir::new(dir.path());
        for round in 0..20u8 {
            let bytes = vec![round; 200_000];
            std::thread::scope(|s| {
                for _ in 0..8 {
                    s.spawn(|| store.put(&bytes, "image/png").unwrap());
                }
            });
            assert_eq!(store.read(&hash_of(&bytes)).unwrap().unwrap(), bytes);
        }
        // no temp file stays behind
        assert_eq!(fs::read_dir(store.dir()).unwrap().count(), 20);
    }

    #[test]
    fn raw_refs_are_found_anywhere() {
        let r = raw_ref("sha256:ab", 1, "image/png");
        let v = json!({"json": {"messages": [{"data": r}]}, "body": json!({"__blob": "sha256:t", "bytes": 3})});
        let mut out = Vec::new();
        collect_raw_refs(&v, &mut out);
        assert_eq!(out, vec!["sha256:ab"]); // the text ref is not raw
    }
}
