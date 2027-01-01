# 0.5.3

- Recognize Google Drive download policy denials when Bisync wraps its abort summary in ANSI terminal colors, and retry with safe exact-path exclusions instead of stopping on the known denial.
- Create and persist Google document browser links before ordinary file transfers; a failed download no longer prevents creating these links. Remove stale owned links only after a successful transfer.

# 0.5.2

- Choose Office export or browser links for native Google documents in whole-folder and selected-folder jobs. Browser links are local HTML files, independent of Insync or a platform-specific shortcut handler.
- Exclude generated and legacy Google document pointers from normal transfers in link mode. Protect matching earlier exports from deletion or re-upload; do not overwrite unrelated local files. Native documents remain cloud-owned.

# 0.5.1

- Automatically rename distinct same-path Google Drive OAuth files by object ID; no deletion, merging or content transfer for rename. Preview reports the proposed changes without renaming. Preserve native Docs export extensions and avoid names already present on either side.
- Detect explicit per-file download denials in structured rclone logs, exclude exact paths on both sides, persist skipped files and retry the remaining transfer. Automatically reinitialize Bisync when a newly blocked path changes filters, respecting empty-source guard and deletion limits. Keep other errors visible.
- Show skipped files and an explicit reset/recheck action in the web interface.

# 0.5.0

- Enable change-triggered synchronization for other configured rclone remotes by polling filtered listing metadata, with retry, startup reconciliation and preemption for interactive actions or transfers. Retain the specialized Google Drive Changes API.
- Simplify the initial OAuth wizard for OneDrive, Dropbox, Box, pCloud and Yandex Disk; highlight additional common storage types and connection hints.
- Explain Google Drive blocked downloads and duplicate objects in the job journal; do not bypass provider protection or automatically remove duplicates.

# 0.4.1

- Add a dedicated app icon, store logo and matching web interface/favicon.

- New job chooser with two workflows: synchronize an entire folder with exclusions, or select one or several individual folders.
- Replace independent trigger checkboxes with an explicit three-way choice: track changes, schedule only, or both. Automatically select supported detectors for the synchronization direction and show only applicable intervals.
- Preserve the existing safe first-run workflow, server-side trigger validation and legacy job compatibility.

# 0.4.0

- Default storage sync creates one full-root job, including future files and folders. Exclude individual files or entire folders using a web picker or literal relative paths. Apply exclusions on both sides and require a new preview and Bisync initialization when filters change.

- Optional automatic synchronization on local filesystem changes and Google Drive Changes API events; per-job debounce and cloud polling interval.
- Native recursive Linux inotify with a metadata polling fallback for network mounts or unavailable watches; respect root-files-only selection.
- Reuse existing rclone OAuth credentials, group change polling per remote, coalesce events, avoid overlapping transfers, retain pending changes during active runs, and retry temporary API errors.
- Optional periodic backup schedule, startup reconciliation, monitor health and last trigger in the web interface. Existing jobs retain their settings and initialization.
- Add native event, mocked Drive API, and real automatic rclone copy regression tests.

# 0.3.3

- Select files directly in the storage root independently of its folders, including alongside existing folder jobs.
- Add a files-only scope to individual jobs, with fixed nonrecursive filters for Copy, Sync and Bisync; keep excluded subfolders untouched.
- Apply the same filters to the empty-source mirror safeguard, and prevent conflicting job scopes.
- Add regression tests for existing folder jobs, root-only and mixed selection, and real rclone transfers.

# 0.3.2

- Simplify job cards to a state-dependent primary action, journal, and additional actions menu; simplify storage actions.
- Prepare Bisync access markers after explicit confirmation as part of the preview action; retain a separate confirmed first run and schedule activation.
- Move the deletion limit into an expandable safety section with clear mode-dependent units and help, hidden for Copy.

# 0.3.1

- Strip ANSI terminal colors and control sequences from the web journal, including previously saved logs, without altering the underlying log files.

# 0.3.0

- Select up to 30 folders in one storage, including nested folders across navigation, and choose a shared destination.
- Preview source/destination mappings and preserve relative folder hierarchy. Create individual disabled jobs and prepare destination directories only after confirmation.
- Prevent overlapping source selections, conflicting destinations and paths overlapping existing write trees; save new jobs together.
- Add folder mapping, batch controller and actual rclone copy tests.

# 0.2.5

- Show a direct, safe Google Cloud Console link whenever API_DISABLED is reported in the web interface.

# 0.2.4

- Add a read-only storage connection check directly in the web interface.
- Show actionable Russian diagnostics for disabled cloud APIs, OAuth failures, permissions, quotas, missing paths, DNS, TLS and network issues; never expose raw provider errors or credentials.
- Distinguish saved configuration from verified file access.

# 0.2.3

- Recover Google Web OAuth when Home Assistant Ingress refuses the cross-site callback with HTTP 401.
- Add a browser-only fallback: paste the complete return URL into the authenticated app; validate the registered redirect URI and OAuth state before exchanging the code.
- Attempt same-origin popup recovery when the browser permits, without weakening Ingress authentication or exposing a port.
- Add callback validation, race safety and recovery tests.

# 0.2.2

- Editable Google Web Client redirect URI; enter either a full callback URL or an HTTPS domain such as Tailscale.
- Automatically append the current Ingress callback path when only a domain is provided.
- Remember the preferred origin in the browser, and provide copy/reset controls.
- Validate HTTPS and reject non-loopback raw IP redirect hosts before starting Google OAuth.

# 0.2.1

- Require a personal Google OAuth client instead of the retiring shared rclone Drive client.
- Clarify Desktop and Web client setup in the browser.
- Verify native OAuth redirect with a synthetic personal client in CI.

# 0.2.0

- Browser-only remote configuration wizard for rclone backends.
- Native OAuth initiated inside the app, with browser return URL submission; optional automatic Google OAuth callback using a registered Web Client.
- Create local/cloud folders and reconfigure remote connections in the UI.
- Transactional temporary configuration; scheduling paused during setup, no token exposure in status.
- Added wizard, OAuth and folder creation tests.

# 0.1.0

- Initial implementation: Ingress web UI in Russian, Google Drive OAuth token and rclone.conf import.
- Multiple jobs and remotes, folder navigation, Copy/Sync/Bisync, dry-run, explicit bisync initialization.
- Per-job scheduler, progress logs, cancellation, deletion limits, access markers and empty-source guard.
- Persistent configuration and task state; no external web port.
