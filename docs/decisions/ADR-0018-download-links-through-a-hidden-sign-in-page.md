# ADR-0018: Download links from the right-click menu through a hidden sign-in page

- **Status:** Accepted (2026-12-14)
- **Date:** 2026-12-14
- **Deciders:** Project owner

## Context
The owner wants to right-click a link in Teams or Outlook (for example a PowerPoint shared in an email) and save
the file without opening it. Qt's standard menu on a link already offers "Save link", but for SharePoint and
OneDrive links it saves what the address answers: the web viewer page, or Microsoft's sign-in page when the
app has no SharePoint session. Teams and Outlook reach SharePoint with tokens, so the profile usually has no
SharePoint cookies, and a plain download cannot finish the sign-in: Microsoft answers with a page that posts a
form by script.

Downloads are admitted only from SERVICE pages (CON-14), and a staged file is refused once its page is gone
(D-067).

## Options considered
### Option A: Plain download of the file's download address from the page that was right-clicked
Smallest. Saves a sign-in page whenever SharePoint wants a sign-in first, which is the usual case.

### Option B: Load the download address in the OneDrive or SharePoint tab
The sign-in works, but a sign-in step replaces what that tab shows.

### Option C: A hidden helper page per download
A third UTILITY purpose, next to sign-out and the organisation lookup. It may only load the file's download
address on the organisation's own addresses, pass Microsoft's sign-in and come back. The file it receives
goes through the usual staging, Save dialog and dangerous-file check.

## Decision
Option C.

- **Menu:** on a link, "Download" sits at the top and replaces "Save link".
- **What Download does** (decided in the domain: `dlp.link_download`, `url.download_address`). The link inside
  Teams' Safe Links page counts, as for M10s.
  - A file on the organisation's SharePoint or OneDrive: the helper page loads its download address.
    - Sharing links (`/:x:/…`, any kind but folders) get `download=1`, without `web=1`.
    - `Doc.aspx`-style links (`sourcedoc=`) and direct file paths use `_layouts/15/download.aspx` under their
      site, with `UniqueId=` or `SourceUrl=`.
  - A folder of the organisation (`/:f:/`) opens in the OneDrive or SharePoint tab. SharePoint's own Download
    makes the zip there.
  - A SharePoint link while the organisation is unknown shows a message pointing to the setting that learns it,
    instead of saving a web page.
  - Any other link is downloaded as "Save link" would.
- **Helper page rules (M2u, purpose DOWNLOAD):**
  - The app-started target must be on the organisation's two hosts.
  - Microsoft's sign-in is allowed only for the Office client IDs and only when it returns to those hosts.
  - From the sign-in, a step back to those hosts continues the chain.
  - Everything else is blocked.
- **Admission:** downloads from a DOWNLOAD helper page are admitted (CON-14 widened to this purpose).
  - The page closes once its file is staged or the download fails.
  - It also closes after 60 s if no download started, with a message: the file could not be downloaded, open the
    link instead.
- **Zip:** no zip for single files. Word, Excel and PowerPoint files are already compressed.

## Consequences
- Download works without opening the file first, with or without a SharePoint session.
- Where Teams or Outlook draw their own right-click menu, Download is not there. Attachments and file cards have
  their own Download.
- Not yet tried against the owner's tenant. The address forms are SharePoint's documented ones, and one that
  fails ends in the 60-s message.
- Folder zips rely on SharePoint's own Download working inside the app (not verified).

## References
- ADR-0003 (functional core for security decisions), CON-14, D-067
- docs/03-system-architecture.md: page kinds, downloads
