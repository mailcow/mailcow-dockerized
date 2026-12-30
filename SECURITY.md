# Security Policy

This policy applies to [mailcow: dockerized](https://github.com/mailcow/mailcow-dockerized).

## Reporting a vulnerability

Report security vulnerabilities **only** through GitHub's private vulnerability reporting:

**[Report a vulnerability](https://github.com/mailcow/mailcow-dockerized/security/advisories/new)** (repository tab *Security*, then *Report a vulnerability*)

Only you and the mailcow maintainers can see the report. Please do **not** report vulnerabilities by e-mail or in public issues, pull requests, discussions, the community forum or chats.

If you already have a fix, describe it in the report. Please do not open a public pull request for it.

Report vulnerabilities in third-party software shipped with mailcow (e.g. Postfix, Dovecot, SOGo, Rspamd, Roundcube) to the respective upstream project. If the issue is caused by the way mailcow configures or integrates that software, report it to us.

## Before you report

Many reports today come from automated scanners and AI tools, and the same finding often reaches us several times. Before you report, please:

- Check the [published advisories](https://github.com/mailcow/mailcow-dockerized/security/advisories) and make sure the issue still exists in the latest release.
- Verify the finding yourself on an installation you own and describe the concrete impact. Tool output alone is not a report.

Reports that only contain unverified tool output, or describe a theoretical issue without a realistic attack path, may be closed with a short answer only.

## What to include

- Affected mailcow version (e.g. `2026-12a`, shown on the admin dashboard) or commit, and the affected component or container.
- A description of the vulnerability and its impact: what can an attacker read, change or execute?
- The access it requires (none, mailbox user, domain admin or admin) and any non-default configuration it depends on.
- Precise steps to reproduce, with relevant requests, logs or screenshots.
- A suggested fix or mitigation, if you have one.

Do not include real credentials or personal data of third parties, and only test against installations you own or are authorized to test.

## How we respond

We work through reports as time allows, most severe first. There is no guaranteed response time, but every report receives an answer in the advisory, even if it takes a while. No report is ignored, so please do not submit it again or contact us through other channels.

1. We review the report, determine the affected versions and assess the severity (CVSS). We also check the code for similar issues.
2. If the issue has already been reported, we close your report as a duplicate. We cannot share details of the other report while it is private.
3. If we do not consider the report a vulnerability, for example because the behavior is intended, we explain why and close it.
4. We fix confirmed vulnerabilities privately. We may ask you for details or invite you to review the fix.
5. The fix is shipped in a new release or revision of the current release series.

Updates are posted in the advisory.

## Supported versions

Security fixes are provided for the latest release series only. A release series consists of the latest monthly release (e.g. `2026-12`) and all of its revisions (`2026-12a`, `2026-12b` and so on). Fixes are not backported to older releases; update to receive them. The only exception is the `legacy` branch: it stays on `2026-12c` and receives security fixes until 2027-07-31 (`./update.sh --legacy`).

| Version | Supported |
| --- | --- |
| Latest release series | ✅ |
| `legacy` branch (`2026-12c`) | ✅ until 2027-07-31 |
| Older releases | ❌ |
| `staging` and `nightly` branches | ✅ fixed in the next release |

## Coordinated disclosure

We publish vulnerabilities as a GitHub Security Advisory in this repository, together with or shortly after the release that contains the fix. The advisory lists the affected and fixed versions and credits the first report we received, unless the reporter prefers to stay anonymous.

For each advisory we request a CVE ID through GitHub. GitHub reviews these requests and may decline to assign a CVE. In that case the vulnerability is published as a GitHub Security Advisory with its GHSA ID only.

Please keep the vulnerability confidential until the advisory is published. If you plan to publish your own write-up, coordinate the date with us in the advisory.

## Comments on this policy

If you have suggestions on how to improve this process, please open a pull request.
