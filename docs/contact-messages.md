# About and Contact pages

The public `/about` and `/contact` pages are linked from the marketing header and site footer. The About page describes the existing research workflow without promising exhaustive coverage or verified AI output.

The Contact form accepts a name (up to 120 characters), email address, and message (up to 1,000 characters). Signed-in visitors receive editable name/email defaults, including after session restoration. Submission is public and the sender details are self-reported; they are not proof of account ownership. The form links directly to the Privacy Notice before submission so a visitor can review how the message is handled.

The Contact form deliberately does **not** require acceptance of the service Terms or a privacy-consent checkbox. Sending a support or pre-contract inquiry does not create a Radar service contract, and the Privacy Notice is transparency information rather than a blanket consent mechanism. Any processing that genuinely requires consent must obtain that consent separately.

Messages are stored in the application database and delivered to **Admin → Messages** (`/admin/messages`). All administrators can read them and explicitly mark them reviewed or new. Opening a message does not mark it reviewed. There is no outgoing email notification or in-app reply workflow in this increment. Administrators can use the supplied address to respond through their normal support channel.

Deployment applies migration `20260915_0027` to create the inbox table. No new environment variables are required. Normal database backups include these records. Downgrading this migration removes stored contact messages.

The public endpoint uses the existing shared rate limiter: five submission attempts per IP per hour, in addition to the global API limits. The API validates inputs independently of the form. Message contents are displayed as plain text. Only authenticated administrators can list or change review status.

## Webflow contact form

With split hosting, the Webflow Contact embed sends a JSON POST directly to
`https://workspace.getresearchradar.com/api/v1/contact`. Its body contains only
`name`, `email` and `message`. Omit credentials. Only a 201 with a receipt
confirms delivery. Keep the draft on failure and respect `Retry-After` on 429.
The form shares the existing admin inbox and IP limits, including on staging.
It does not prefill account details or use Webflow form storage.

The workspace contact endpoint accepts the configured public origin, plus
`https://scientific-research-radar.webflow.io` only for `https://getresearchradar.com`.
The browser policy covers only anonymous JSON contact submissions. The API
rejects cookies and authorization headers on these cross-origin submissions.
Review the exact staging origin in `app/api/contact_cors.py` when renaming
or retiring the preview. No DNS, environment or database changes are needed.

The public domain is only a browser origin. The application rejects API requests
addressed to that host in split mode. Check OPTIONS on the workspace for both
origins with requested method POST and header Content-Type. Verify that a
different origin and the login endpoint do not receive an allowed origin.
Exercise successful submissions with an isolated database. Do not retry
automatically after an ambiguous failure, as a message may already be stored.

## Acceptance checks

- Open About and Contact from both marketing navigation and footer, on desktop and mobile.
- Submit while signed out; confirm the message appears in the admin inbox.
- Open Contact while signed in, including a page reload; verify full name/email defaults remain editable.
- Verify blank fields, invalid email, the 1,000-character limit, and preservation of input after a failed submission.
- Check long names, multiline messages, and text containing HTML in the admin inbox and review dialog.
- Mark a message reviewed, reload, then mark it new. Confirm a regular non-admin account cannot open the inbox.
