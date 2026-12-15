# Zammad Agent Guide

This guide applies inside the `zammad/` repository.

## Purpose

- This repository runs Prudai's customer support stack at `https://support.prudai.com`.
- It is used for customer tickets, the public knowledge base, Prudai SSO login, and AI-assisted first-response support.
- The goal is to let customers self-serve or receive fast AI help first, while escalating to human staff when the AI detects risk, security, billing, account-access, outage, or insufficient documentation coverage.
- The public service health page for Prudai is `https://status.prudai.com`.

## Playwright SSO Testing

- Use `codex@prudai.com` as the default Playwright login for Prudai SSO browser testing.
- Read credentials from the local-only file `/root/.codex/secrets/playwright-codex.env`.
- Do not store the password in repo files, tests, fixtures, or commits.
- Save refreshed Playwright storage state files under `/root/.codex/secrets/` when you need an authenticated browser session.

## Main Services

- `zammad-railsserver`, `zammad-scheduler`, `zammad-websocket`, and `zammad-nginx` run the core Zammad app.
- `zammad-autoreply` receives Zammad webhooks and writes AI-generated ticket replies and internal notes.
- `litellm` powers the AI decision and response layer used by `zammad-autoreply`.
- PostgreSQL, Redis, and Memcached provide storage, queues, and caching.

## How It Works

### Login and portal

- Customers log in at `https://support.prudai.com/#login`.
- Prudai SSO is the primary login path.
- Dutch (`nl-nl`) and light mode are the intended defaults.
- Custom login, portal, knowledge-base, and ticket UI behavior lives in:
  - `docker/zammad-assets/application.html.erb`
  - `docker/zammad-assets/knowledge_base.html.erb`
  - `docker/zammad-assets/prudai-support.css`

### Knowledge base

- Zammad hosts Prudai's public docs in Dutch and English knowledge bases.
- The docs sync flow pulls content from Prudai docs into Zammad.
- Main files:
  - `bin/docs-sync.py`
  - `bin/run-docs-sync.sh`
  - `systemd/zammad-docs-sync.service`
  - `systemd/zammad-docs-sync.timer`
  - `bin/docs-sync-gated-report.py`
- Tests: `/usr/bin/python3 bin/test_docs_sync.py` (network-free). `DOCS_SYNC_PATH=<kopie>`
  points the suite at a mutated copy — that is how the non-vacuity probe is run.
- Droogloop (leest alleen, schrijft niets): `python3 bin/docs-sync.py --dry-run`.

#### SSO-afgeschermde docs-pagina's mogen NIET in de kennisbank

De kennisbank op `support.prudai.com` is anoniem leesbaar. Een paar
docs-pagina's staan juist achter Keycloak-SSO; die in de KB publiceren maakt de
afscherming waardeloos (gemeten 09-09-2026: 8 artikelen anoniem HTTP 200).
`docs-sync.py` slaat ze daarom over **bij het ontdekken** — ze worden niet eens
opgehaald. Sinds 09-09-2026 serveert de host-nginx-vhost wél een `robots.txt`
(`Disallow: /` + `Allow: /help` + `Allow: /assets/`, locatieblok in
`nginx/support.prudai.com.conf`); dat vraagt nette crawlers om niet te
indexeren en is géén afscherming — de KB blijft anoniem opvraagbaar.

- Eén bron van waarheid: `/root/marketing/docs/gated-pages.json` in de docs-repo
  (override met `DOCS_GATED_PAGES_FILE`). Nooit een tweede lijst hier bijhouden.
- Een slug op de lijst schermt ook alles **eronder** af (`maia` → `maia/afletteren`;
  per padsegment, dus `maia-extra` blijft publiek). Vóór 15-12-2026 vergeleek de sync
  alleen de hele slug: zeven `maia/*`-pagina's kwamen anoniem in de NL-KB en de EN-run
  stierf op een 404 (de docs-site geeft gated pagina's geen EN-fallback). Prune-bescherming,
  droogloop en rapport volgen dezelfde regel (`slug_is_gated`).
- Fail-closed: is die lijst onleesbaar, leeg of van de verkeerde vorm, dan stopt
  de sync met exit 1. De fout die we repareren is "publiceert te veel", dus een
  rode unit is de veilige kant.
- Al gepubliceerde artikelen worden door de sync **niet** verwijderd of
  ingetrokken — dat is een besluit van Beau. `bin/docs-sync-gated-report.py`
  toont in droogloop welke artikelen het betreft, hun anonieme statuscode en wat
  intrekken zou doen (archiveren, terug te draaien met één `unarchive`).
  Beau heeft dat besluit op 09-09-2026 genomen: de acht toen gepubliceerde
  artikelen (nl 3/21/64/65, en 24/43/66/67) zijn gearchiveerd en geven anoniem
  404. De sync kan ze niet terugzetten — `archived_at` komt in `docs-sync.py`
  niet voor.

#### What the KB sanitizer does to your HTML (verified against Zammad 7.0.0)

Answer bodies are sanitized server-side on save (`config/initializers/html_sanitizer.rb`
plus `KnowledgeBase::Answer::Translation::Content#sanitize_body`). There is no bypass —
the API and the UI go through the same `before_save`. Four traps that have already cost
time here:

- **Remote images are deleted, not just blocked.** `Scrubber::Wipe#remove_unsafe_src`
  removes any element whose `src` starts with `http`, `ftp` or `//`. An
  `<img src="https://docs.prudai.com/...">` disappears *including its alt text*. A
  relative `src` survives but resolves against support.prudai.com, which 404s. The only
  way to show a picture inline is a base64 `data:` URI, which Zammad converts into a real
  attachment. `docs-sync.py` therefore renders `![alt](src)` as a labelled link.
- **The autolinker rewrites URLs inside `<code>`.** `scrubber/link.rb` skips only `<a>`
  and `<pre>`, and `URI.extract` stops at the first `<`, so a URL containing a placeholder
  comes back as an anchor covering only part of the code span. Any body comparison must
  ignore anchor tags inside `<code>` or the article is re-written on every run.
- **`class` is limited to `js-signatureMarker` / `yahoo_quoted` / `zammad-table`**, and
  every `id` is stripped. Use `class="zammad-table"` on tables — without it they render
  borderless in the portal.
- **`<span>` is unwrapped in KB content** (unlike ticket articles): `RemoveLineBreaks`
  runs on this path only. Use `<strong>`/`<em>`, never a span.

### Ticket flow

- A customer creates a ticket from the portal or sends a follow-up on an existing ticket.
- Zammad triggers a webhook to `zammad-autoreply`.
- `zammad-autoreply` retrieves the ticket articles, searches the Prudai knowledge base, asks the model for a decision, and then:
  - posts a public reply if the docs clearly answer the question
  - posts a public escalation notice plus an internal note if a human should take over
  - posts an internal handoff note if the AI cannot safely answer from docs
- Follow-up customer messages should continue the AI conversation until escalation is needed.

### Escalatie → KLANTMELDING in CATO

- `bin/zammad-cato-meldingen.py` (systemd `zammad-cato-meldingen.timer`, elk kwartier) zet
  elk ticket met tag `ai-escalate` van een **bekende klantorganisatie** als notitie
  KLANTMELDING (afhandeling OPEN; al gesloten ticket → meteen OPGELOST) in CATO, via de
  cato-CLI. Bekend = het e-maildomein van de klant is het **primaire** domein van precies één
  CATO-bedrijf (exacte host). Gratis mail, Prudai zelf, geen of meerdere treffers worden
  geteld en overgeslagen, niet geraden.
- Zoeken in Zammad gaat via een SQL-conditie (`POST /tickets/search` met `condition`, zonder
  `query`), niet via Elasticsearch: dat geeft bij een ES-fout een lege lijst met HTTP 200, en
  de index miste op 20-10-2026 één van de 17 escalaties. Venster: aangemaakt sinds `--since`
  (14 dagen), plus oudere tickets die nog open staan en sindsdien zijn bijgewerkt.
- Eén notitie per ticket: noemt al een notitie `#<nummer>` in de titel (ook handwerk), dan
  gebeurt er niets. Sluit het ticket in Zammad, dan zet het script zijn eigen notitie op
  OPGELOST (ticket gelezen op id uit de link in de notitie); notities zonder de handtekening "Automatisch vastgelegd door zammad-cato-meldingen."
  raakt het niet aan.
- Alleen metadata in CATO (nummer + link, datum, categorie-/signaaltags) — nooit onderwerp of
  berichttekst. Leest Zammad met `secrets/autoreply.token`; schrijft niets in Zammad. Waarom
  niet in de autoreply-container: het enige schrijfpad naar CATO is de cato-CLI op de host.
- Een fout bij één ticket stopt de rest niet, maar de run eindigt met exit 1 (zichtbaar als
  mislukte unit in `systemctl --failed`); `flock` voorkomt twee runs tegelijk.
- Droogloop: `/usr/bin/python3 bin/zammad-cato-meldingen.py [--since YYYY-MM-DD]`;
  tests: `/usr/bin/python3 bin/test_zammad_cato_meldingen.py` (netwerkvrij).
  `ZCM_PATH=<kopie>` richt de suite op een gemuteerde kopie: zo draai je de breekproef.

## Notification Rules

- Staff email notifications are intended for:
  - new ticket creation
  - AI escalation to a human
- Staff should not receive an email for every routine follow-up message in an AI conversation.
- AI-written public replies set `send-auto-response: false` to avoid noisy auto-response behavior.
- Escalations must be visible to the customer with a public message, not only an internal note.

## Provisioning

- `bin/provision-zammad.sh` is the main Prudai-specific setup entrypoint.
- It configures:
  - Prudai branding and logos
  - Dutch locale defaults
  - Prudai OIDC / SSO
  - knowledge bases
  - service users and API tokens
  - SMTP sender configuration
  - AI webhook triggers
  - escalation notification triggers
  - agent notification defaults
- After changing Zammad setup logic, this script usually needs to be re-run.
- The support@ e-mail channel (Microsoft 365 Graph) has its own entrypoint,
  `bin/provision-email-channel.sh plan|apply|activate|deactivate`; it restarts nothing.
  Design, risks, rollout, rollback and the browser-agent prompts:
  `docs/email-channel-support.md`. Never pick the Inbox as fetch folder and never
  leave "Keep messages on server" on its UI default ("no" deletes the mail in M365).
  `ZAMMAD_AI_ON_EMAIL` (default 0) keeps the AI off e-mail articles in both scripts.

## Important Files

- `bin/provision-zammad.sh`
  - Main configuration and trigger provisioning logic.
- `docker/autoreply/app.py`
  - AI webhook handler and ticket reply logic.
- `docker-compose.yml`
  - Base service definitions.
- `docker-compose.override.yml`
  - Prudai-specific runtime overrides and asset versioning.
- `docker/zammad-assets/application.html.erb`
  - Global app shell customization, localization helpers, and ticket/login UI tweaks.
- `docker/zammad-assets/knowledge_base.html.erb`
  - Knowledge base shell customization.
- `docker/zammad-assets/prudai-support.css`
  - Prudai-specific styling.

## Common Operations

- Rebuild and restart the support stack:
  - `docker compose -f docker-compose.yml -f docker-compose.override.yml up -d --build --force-recreate`
- Rebuild only the AI autoreply service:
  - `docker compose -f docker-compose.yml -f docker-compose.override.yml up -d --build --force-recreate --no-deps zammad-autoreply`
  - Keep `--no-deps`: without it `--force-recreate` also recreates `zammad-railsserver` and `zammad-nginx` (its dependencies), which takes support.prudai.com down for ~30 s (happened 08-10-2026).
- Apply Prudai provisioning again:
  - `bash bin/provision-zammad.sh`
- Check autoreply logs:
  - `docker logs -f zammad-zammad-autoreply-1`
- Check scheduler logs:
  - `docker logs -f zammad-zammad-scheduler-1`
- Check Rails logs:
  - `docker logs -f zammad-zammad-railsserver-1`

## Working Notes

- The repo may have uncommitted local customization work. Do not reset unrelated changes.
- Asset changes often require both a container rebuild and a cache-busting asset version bump in `docker-compose.override.yml`.
- Zammad upgrade: bump the `${VERSION:-x}` default in **both** `docker-compose.yml` and `docker-compose.override.yml` (updatecli only bumps the former). Never put `VERSION` back in `kv/prod/zammad/app`: it was removed on 10-12-2026 because a stale value there rewrote `.env` on every render.
- If a ticket-page or login-page UI change appears not to apply, verify the live asset bundle version before assuming the code is wrong.
- If AI replies stop appearing, check:
  - Zammad trigger provisioning
  - scheduler jobs for `TriggerWebhookJob`
  - `zammad-autoreply` logs
  - whether the ticket article came from a customer
- If the UI appears in English or dark mode unexpectedly, verify both:
  - `Setting.get('locale_default')`
  - user preferences in Zammad

## Security readiness (Q4-2026)

- `docs/security-readiness-q4-2026.md` holds the ops steps and design notes for
  findings ZAM-1 … ZAM-7 (least-privilege autoreply token, `organizations.shared`
  default false, optional Elasticsearch auth). Read it before re-running
  `bin/provision-zammad.sh` or touching the autoreply service account.
- Zammad has **no tenant primitive**: never put two customer companies in one
  organization, and never give a customer `Agent`. Details in that document.
- Tests for `docker/autoreply/app.py` and the provisioning contract:
  `.venv/bin/pytest docker/autoreply -q` (see `docker/autoreply/tests/README.md`).

## Git

- If you create a commit from this repo, use the format:
  - `type(scope): message`
- Example:
  - `fix(zammad): suppress routine ticket update emails`
