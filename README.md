<p align="center">
  <img src="data/web/img/cow_mailcow.svg" alt="mailcow" width="120">
</p>

<h1 align="center">mailcow: dockerized</h1>

<p align="center"><b>The open-source mail server with the "moo"</b> 🐮 + 🐋 = 💕<br><sub>Open source, GPL-3.0, since 2016</sub></p>

<p align="center">
  <a href="https://github.com/mailcow/mailcow-dockerized/releases/latest"><img src="https://img.shields.io/github/v/release/mailcow/mailcow-dockerized?label=release" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/mailcow/mailcow-dockerized" alt="License"></a>
  <a href="https://docs.mailcow.email/"><img src="https://img.shields.io/badge/docs-docs.mailcow.email-blue" alt="Documentation"></a>
  <a href="https://translate.mailcow.email/engage/mailcow-dockerized/"><img src="https://translate.mailcow.email/widgets/mailcow-dockerized/-/translation/svg-badge.svg" alt="Translation status"></a>
</p>

<p align="center">
  <a href="https://docs.mailcow.email/getstarted/install/"><b>Get started</b></a> |
  <a href="https://demo.mailcow.email">Live demo</a> |
  <a href="https://mailcow.email/">Blog</a> |
  <a href="https://mailcow.email/roadmap/">Roadmap</a> |
  <a href="https://community.mailcow.email">Community</a>
</p>

mailcow: dockerized combines Postfix, Dovecot, Rspamd, SOGo and more into one complete mail server with webmail, calendars, contacts and spam protection. Docker-based, with a modern web interface, on your own server.

## What's inside

Proven open source components, preconfigured and updated together.

<table>
  <tr><td><b>Postfix</b><br><sub>Mail transfer agent</sub></td><td><b>Dovecot</b><br><sub>IMAP, POP3 and Sieve</sub></td><td><b>Rspamd</b><br><sub>Spam filter and DKIM</sub></td><td><b>SOGo</b><br><sub>Webmail, calendar and contacts</sub></td></tr>
  <tr><td><b>ClamAV</b><br><sub>Virus scanner</sub></td><td><b>MariaDB</b><br><sub>Database</sub></td><td><b>Redis</b><br><sub>Cache and settings</sub></td><td><b>Nginx</b><br><sub>Web server</sub></td></tr>
  <tr><td><b>Unbound</b><br><sub>DNSSEC resolver</sub></td><td><b>ACME</b><br><sub>Let's Encrypt certificates</sub></td><td><b>Netfilter</b><br><sub>Brute-force protection</sub></td><td><b>Olefy</b><br><sub>Office macro scanner</sub></td></tr>
</table>

### Why so many containers?

- **Proven software:** Postfix, Dovecot and Rspamd, hardened over decades, not reimplemented.
- **Isolated:** if the web interface or virus scanner fails, mail keeps flowing.
- **Targeted updates:** a fix in one component means one new image.
- **Familiar:** every component is configured as usual, your know-how applies.
- **Optional:** turn off ClamAV, SOGo, full-text search or Olefy in `mailcow.conf`.

The containers add almost no overhead, most memory goes to ClamAV and full-text search.

## Get started

The documentation guides you through the installation:

1. [System requirements](https://docs.mailcow.email/getstarted/prerequisite-system/)
2. [DNS records](https://docs.mailcow.email/getstarted/prerequisite-dns/)
3. [Installation](https://docs.mailcow.email/getstarted/install/)

Rather have it run for you? The mailcow team runs your mailcow with [managed mailcow](https://cp.servercow.de/product/managed-mailcow) or helps you directly with a [support package](https://servercow.de/en/mailcow/#help).

Need a server? These [VPS providers](https://mailcow.email/vps/) are verified to work well with mailcow.

## Updates

mailcow is released monthly (`YYYY-MM`), with revisions for fixes (`YYYY-MMa`, `YYYY-MMb` and so on). Update in your mailcow directory:

```bash
./update.sh
```

All changes are in the [release notes](https://mailcow.email/releases/), options and details in the [update guide](https://docs.mailcow.email/maintenance/update/). New features can be tested in the `nightly` branch or on the [nightly demo](https://nightly-demo.mailcow.email) first; nightly is for testing only.

## Help and support

- [Documentation](https://docs.mailcow.email/)
- [Community forum](https://community.mailcow.email)
- Telegram: [mailcow](https://t.me/mailcow) and [mailcow Off-Topic](https://t.me/mailcowOffTopic)
- Bugs and feature requests: [GitHub issues](https://github.com/mailcow/mailcow-dockerized/issues)

Stuck? Our [support packages](https://servercow.de/en/mailcow/#help) help directly from the developers of mailcow, and with [managed mailcow](https://cp.servercow.de/product/managed-mailcow) the mailcow team maintains your server for you.

## Security

🐛 **If you found a security issue, please [report it privately on GitHub](https://github.com/mailcow/mailcow-dockerized/security/advisories/new), see [SECURITY.md](SECURITY.md).**

## Contributing

Pull requests are welcome, always against the `staging` branch. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first. Translations are done on [translate.mailcow.email](https://translate.mailcow.email/engage/mailcow-dockerized/).

## Help keep mailcow free

mailcow is completely open source and free to use without restrictions. Your support goes straight into its development.

- **[Stay Awesome License (SAL)](https://cp.servercow.de/product/mailcow-stay-awesome-lizenz-sal):** a voluntary contribution, as often as you like. 100% goes into developing and maintaining mailcow, and the mailcow backend shows your support.
- **[GitHub Sponsors](https://github.com/sponsors/mailcow):** sponsor mailcow monthly or once, directly on GitHub.

No budget? Spreading the word helps a lot too, and so does helping others in the [community](https://community.mailcow.email). Moo!

### Many thanks to our GitHub Sponsors ❤️

A big thank you to everyone supporting us on GitHub Sponsors, your contributions mean the world to us! Special thanks to the following amazing supporters:

**100$/month**

<a href="https://www.colba.net/"><img src="https://avatars.githubusercontent.com/u/204464723" height="58" alt="Colba.net"></a>
<a href="https://www.maehdros.com/"><img src="https://avatars.githubusercontent.com/u/173894712" height="58" alt="Maehdros"></a>
<a href="https://garske-systems.de/"><img src="https://garske-systems.de/img/logo_min.png" height="58" alt="Garske Systems"></a>

**50$/month**

<a href="https://github.com/vnukhr"><img src="https://avatars.githubusercontent.com/u/7805987?s=52&v=4" height="58" alt="vnukhr"></a>
<a href="https://github.com/humiico"><img src="https://avatars.githubusercontent.com/u/110134705?s=52&v=4" height="58" alt="humiico"></a>

## Follow mailcow

[Blog](https://mailcow.email/) | [𝕏](https://x.com/mailcow_email) | [Mastodon](https://mailcow.social/@doncow) | [Telegram](https://t.me/mailcow)

## License

mailcow itself is released under the [GNU General Public License, Version 3](LICENSE). It makes use of various open-source software with their own licenses; please make sure you agree with them before using mailcow.

mailcow is a registered word mark of The Infrastructure Company GmbH, Parkstr. 42, 47877 Willich, Germany. The project is managed and maintained by The Infrastructure Company GmbH.

Originated from [@andryyy](https://github.com/andryyy) (André).
