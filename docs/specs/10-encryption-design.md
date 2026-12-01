# 10 — Encryption and key custody: design contract

Status: **design delivered with 2.1; no encryption, recipient management or key
escrow operation is implemented**. Existing archives remain plaintext ordinary
TAR/gzip/zstd plus their declared metadata. This document cannot be used as an
encryption command guide for the current release.

## Threat and preservation goals

Protect archive payloads and sensitive filenames/metadata when an offline copy
is lost or accessed without authority. Keep recovery possible without an
Archivist database, a remote account or an organization-specific key service.
Separate confidentiality from consistency, authenticity, custody and long-term
availability. Encryption cannot preserve a lost key, repair damaged media or
make a compromised source machine trustworthy.

The proposed implementation delegates cryptography to the external
[age file format](https://c2sp.org/age) and a qualified implementation. It must
not implement a new cipher, key derivation scheme or substitute homemade streaming
checksums for authenticated decryption. The external format and supported
recipient types need an exact pinned compatibility contract and independent
implementation test vectors before a release claims support.

## Proposed packaging and feature negotiation

Compression precedes encryption. Build and verify the ordinary package first;
encrypt a complete inner recovery unit containing its encoded payload, member
manifest, receipt and private catalogue fragment. Preserve original logical
membership and required directory-metadata closure inside that unit. Each
recipient-capable unit must remain recoverable without another encrypted
package's secret metadata.

A minimal outer catalogue may disclose format/profile versions, opaque package
identifiers, ciphertext lengths/hashes, sequence/placement and required tools.
It must not accidentally expose original paths, directory names, content hashes,
comments, previews or user attributes through unencrypted sidecars or HTML.
Recipient identifiers and ciphertext lengths still leak information; document
that exposure rather than describing the envelope as anonymous. Metadata hiding
is an explicit profile property, not a checkbox inferred from encrypted payloads.

Use a new required feature and versioned envelope when the schema is finalized.
An older reader must reject it rather than attempt to decode ciphertext as TAR.
Keep the inner ordinary format and its existing reader unchanged where possible.
The envelope includes readable bootstrap instructions and an independently
runnable decrypt/verify/extract helper whose source can be audited. No key or
password is included in that helper, its catalogue or the SHA256SUMS file.

## Keys and recipients

The first proposed profile uses explicit age recipient identities. Passphrase
support, SSH recipients and hardware/plugin recipients are separate capability
choices because their custody and future dependency risks differ. Require a
known supported recipient encoding, reject duplicate/empty recipient sets and
show the exact recipients being approved. Never derive a secret from a filename,
barcode, project UUID or archive hash.

The application may pass public recipients through documented arguments. Secret
identities/passphrases must use an explicitly reviewed private-file, file
descriptor or prompt channel appropriate to the chosen implementation. Never
include secrets in the process command line, browser URL, ordinary operation
journal, crash report, shell history or exported review. Disable uncontrolled
tool output that could reveal sensitive data, and preserve useful errors without
echoing secret material.

A key-custody record stores only nonsecret identifiers, owner-declared locations,
validation date and recovery-drill result. It is not the key. The operator needs
at least one independently stored recovery identity whose availability is proved
by an actual decrypt/restore exercise. A statement that escrow exists is not a
successful drill. Do not prescribe the operator's retention, geographic storage
or identity-sharing policy without explicit requirements.

Changing the recipient set creates a new encrypted artifact and receipt; never
silently rewrite already published ciphertext. Removal of a recipient does not
revoke that recipient's access to old copies they already hold. Catalogue updates
cannot erase that prior capability. Compatibility and rotation instructions
must state this limitation directly.

## Build and independent verification

The proposed flow is: ordinary build/content verification; reviewed recipients;
encryption into an owned new partial; full authenticated decrypt into a bounded
verification pipeline or owned private temporary storage; verification against
inner manifest/receipt; exclusive publication of ciphertext and outer metadata.
A successful encrypt process exit alone is insufficient to call it recoverable.

Private temporary storage requirements are explicit: required free space,
permissions, retained-partial policy and cleanup failures. If plaintext staging
is retained by design, the interface says so before encryption. File deletion
is not claimed to securely erase SSD snapshots, filesystem copies or backups.
A streaming verifier can avoid another persistent plaintext copy, but must not
publish restored output before complete authentication and inner verification.

Independent recovery uses only the medium, external documented tool, preserved
recovery identity and the supplied bootstrap/reader. Verify outer lengths/hashes,
perform authenticated decryption, validate the entire inner kit and payload, then
publish a new restore directory using the existing path and no-replace rules.
Wrong/missing keys, authentication failure, truncation or a decoder mismatch leave
an explicit failure and never create a successful final restore. Content/path
validation is still required after decryption.

## Parity, replication and capacity

For encrypted sets, optional PAR2 protects the stored ciphertext and public
recovery envelope, not an accidentally exposed private manifest. Its block/index
cost is measured and included in placement. A repaired ciphertext must pass
normal authentication and inner verification before use. Independent replica
copies remain byte-identical ciphertext with separate verification events.

Measure actual encrypted object lengths before final media copy. Forecasts may
report observed overhead, but cannot assume deterministic ciphertext, identical
sizes across implementations or compression savings after encryption. Ciphertext
SHA-256 identifies that encoded artifact; logical identity remains in the private
inner evidence. Capacity failure retains the staged original and owned partial;
it never causes silent deletion of a key or plaintext source.

## Failure and acceptance matrix

| Exercise | Required outcome before support |
|---|---|
| Correct independently stored identity | Full restore with source, workspace and original application absent |
| Missing/wrong identity or passphrase | Clear failure; no published plaintext output or secret in logs |
| Truncated, bit-flipped or reordered ciphertext | Authentication failure; no successful partial interpretation |
| Corrupted inner manifest/path despite valid envelope fixture | Existing strict kit/path/content rejection |
| Recipient rotation or old receipt reuse | Distinct artifact/recipient evidence; old bytes never rewritten |
| Interrupted encryption/decryption/tool timeout | Owned process reaped, partial policy honored, no ambiguous success |
| PAR2 repair of damaged ciphertext copy | Repair followed by full authentication and ordinary content verification |
| Older/unsupported decoder or recipient plugin | Explicit unsupported capability, no insecure downgrade |
| Metadata disclosure audit | No filenames, private hashes, attributes or secrets in public catalogue/UI/log exports |
| Key-custody drill on a separate installation | Recorded actual identity availability and independently verified restore |

Add malicious tool-output, long-input, progress-observer and cancellation tests
using the existing process wrapper. Use published external-format vectors and
at least one independent decoder in addition to deterministic adapter fixtures.
Review how GUI prompts, HTTP state and failure reports handle secrets before
exposing the feature. Actual cryptographic/independent-recovery evidence and an
explicit compatibility decision are prerequisites; the 2.1 design document is
not a completed implementation or security audit.
