# Cledoo MCP — talk to your Odoo from Claude, ChatGPT, Copilot or Le Chat

[![License: LGPL-3](https://img.shields.io/badge/license-LGPL--3.0-blue.svg)](LICENSE)
[![Odoo 18](https://img.shields.io/badge/Odoo-18.0-875A7B.svg)](../../tree/18.0)
[![Odoo 19](https://img.shields.io/badge/Odoo-19.0-875A7B.svg)](../../tree/19.0)
[![Odoo 20](https://img.shields.io/badge/Odoo-20.0-875A7B.svg)](../../tree/20.0)
[![MCP](https://img.shields.io/badge/protocol-MCP-black.svg)](https://modelcontextprotocol.io)

Turn your Odoo instance into a native **MCP (Model Context Protocol)** server.
Install one module, flip one switch, and your AI assistant — **Claude,
ChatGPT, GitHub Copilot, Mistral's Le Chat, Cursor, or any MCP client** —
connects directly to `/mcp` on your own server:

> *"Which invoices are overdue for the Paris subsidiary?"*
> *"Summarize the last 3 exchanges with Acme and log them on the deal."*
> *"Which manufacturing orders risk missing their delivery this week?"*

Every call runs as a **real Odoo user, under their existing ACLs, record rules
and field rights** — exactly what they can see and do in the Odoo UI, nothing
more. No external server, no SaaS relay: your data never leaves your instance.

## Highlights

- **One-click connection from AI chat apps** — built-in **OAuth 2.1** with a
  consent screen: paste your MCP URL into claude.ai, ChatGPT or Le Chat, log
  into Odoo, approve. Revoke any connected agent at any time. Plain Odoo API
  keys work side by side for header-capable clients.
- **18 MCP tools** — `whoami`, `list_models`, `get_model_fields`,
  `search_records`, `get_record`, `count_records`, `describe_access`,
  `aggregate_records` (GROUP BY stats), `get_messages` / `post_message`
  (chatter), `export_records` (CSV/XLSX), `print_report` (any Odoo report as
  PDF/HTML), `read_resource` (attachments), `list_modules`, `create_record`,
  `update_record`, `delete_record`, `mcp_analytics` (AI activity snapshot,
  administrators only).
- **Token-efficient by design** — a curated, admin-editable model catalog (not
  a 500-model dump), compact field metadata, no inline binary blobs,
  pagination probes and a 100 kB response guard.
- **Governance included** — an AI access mode with guardrails, a read-only
  switch, per-connection scopes, policies, data masking, quotas, alerts and an
  audit trail. See [Governing the AI](#governing-the-ai).
- **MCP chatter badge** — messages written through MCP get a small "MCP" badge
  with the AI client's name, so humans always know who wrote what.
- **Built for operations** — a `/mcp/health` endpoint that self-diagnoses the
  most common deployment issues, per-connection rate limiting. Multi-company
  aware. Tested on Odoo 18, 19 and 20 (Community edition for 20).
- **Zero dependencies** — stdlib-only Python, no extra process to host, no
  call to any external service.

## Quickstart

1. Drop `cledoo_mcp/` on your addons path and install it from Apps
   (use the branch matching your Odoo series: [`18.0`](../../tree/18.0),
   [`19.0`](../../tree/19.0) or [`20.0`](../../tree/20.0)). Detailed steps in
   [Installation](#installation) below.
2. **Settings > General Settings > MCP Server** → enable. The endpoint URL is
   shown once enabled. (Restart a long-running Odoo process so it serves the
   new route.)
3. Connect a client:
   - **OAuth-capable AI clients** (claude.ai, Claude Desktop, ChatGPT, Le
     Chat…): add a custom connector with `https://<your-odoo>/mcp` — OAuth
     flow, no key to copy.
   - **Any header-capable client**: create an Odoo API key (Preferences >
     Account Security) and send `Authorization: Bearer <key>`.

Test from a shell:

```bash
curl -s -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -X POST https://your-odoo/mcp \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

**Requirement:** works only where custom addons can be installed —
**On-Premise or Odoo.sh**. It will never work on Odoo Online (SaaS).

## Installation

Download the module from the Odoo Apps Store (a zip archive) or clone this
repository, then:

1. Unzip the archive — you get a `cledoo_mcp/` folder.
2. Copy that folder into an addons directory of your server: any path listed
   in `addons_path` in your `odoo.conf` (on the official Docker image,
   `/mnt/extra-addons` mounted as a volume works out of the box).
3. Restart the Odoo service.
4. Enable developer mode, then go to **Apps → Update Apps List**.
5. Search for *Cledoo MCP* and click **Install**.

Do **not** use the **Apps → Import Module** upload screen: that importer only
handles data-only modules and cannot load this module's Python code — always
go through the addons path as described above.

On **Odoo.sh**: no zip to upload — commit the `cledoo_mcp/` folder to the
GitHub repository linked to your project; the next build installs it.

### Upgrading from 1.x

Replace the `cledoo_mcp/` folder with the new one, restart Odoo and upgrade
the module (**Apps → Cledoo MCP → Upgrade**, or `-u cledoo_mcp`). Existing
connections, API keys and settings are kept. What changes:

- The AI access mode starts on **Full access**: nothing your AI clients could
  do before is blocked by the upgrade.
- Every MCP call is now recorded in **MCP > Activity** (argument names only,
  never values), kept 180 days by default.
- A new **MCP** menu appears for administrators.
- The opt-in anonymous usage statistics are removed, with their scheduled
  action and parameters. The module no longer contacts any external service.

### Installation (français)

Téléchargez le module depuis l'Odoo Apps Store (une archive zip) ou clonez ce
dépôt, puis :

1. Dézippez l'archive — vous obtenez un dossier `cledoo_mcp/`.
2. Copiez ce dossier dans un répertoire d'addons de votre serveur : n'importe
   quel chemin listé dans `addons_path` de votre `odoo.conf` (sur l'image
   Docker officielle, `/mnt/extra-addons` monté en volume fonctionne
   directement).
3. Redémarrez le service Odoo.
4. Activez le mode développeur, puis **Apps → Mettre à jour la liste des
   applications**.
5. Cherchez *Cledoo MCP* et cliquez sur **Installer**.

N'utilisez **pas** l'écran **Apps → Importer un module** : cet importeur ne
gère que les modules de données et ne peut pas charger le code Python de ce
module — passez toujours par l'addons path comme décrit ci-dessus.

Sur **Odoo.sh** : pas de zip à téléverser — commitez le dossier `cledoo_mcp/`
dans le dépôt GitHub lié à votre projet ; le build suivant l'installe.

Mise à jour depuis une 1.x : remplacez le dossier, redémarrez Odoo et mettez
le module à jour. Les connexions et réglages existants sont conservés ; le
mode d'accès de l'IA démarre sur **Accès complet**.

## Security model

- Every caller is authenticated as a real Odoo user (API key or OAuth token).
- Every ORM call runs under that user's ACLs, record rules and field rights.
- Write tools (`create_record`, `update_record`, `delete_record`,
  `post_message`) run plain `create`/`write`/`unlink` as that user.

The governance layer below only ever restricts further; it never grants
anything Odoo would refuse. The first line of defense stays the same: connect
the AI as a dedicated Odoo user with tight access rights.

## Governing the AI

### AI access mode

**Settings > MCP Server > Security > AI access mode** — one choice:

| Mode | What an AI connection may do |
|------|------------------------------|
| **Full access** (default) | Everything its Odoo user can do. |
| **Guardrails** | Everything its user can do, minus the guardrails. |
| **Guardrails, except MCP Superpower users** | Guardrails for everyone, lifted for the connections of the few users you add to the *MCP Superpower* group (picked on the same settings screen). |

The guardrails:

1. **No outbound communication.** The AI cannot post to partners or
   followers, send from the mail composer, create or edit outgoing mail, or
   schedule messages. Internal notes stay possible.
2. **No change to security settings or automations.** The AI cannot write to
   system parameters, groups, access rights, record rules, API keys, server
   actions, scheduled actions, automation rules, any MCP configuration, or a
   user's group membership.
3. **Your guardrail rules.** Policy rules with the verdict *Guardrail* block
   the writes they match. One ships by default: *No record deletion by AI*.
   Edit or disable it in **MCP > Rules > Policies**.

A blocked call returns a clear message; a person can still do the action in
Odoo. The outbound guardrail covers Odoo's own mail paths; it does not cover
SMS, nor apps that queue their own sends (mass mailing, marketing
automation) — deny writes on those models with a policy rule if you use them.

In every mode, an AI connection can never write to the MCP configuration
itself (rules, masks, quotas, audit rows, this module's parameters). Guardrails are not a sandbox for administrator-level connections: an
Odoo administrator has other ways to run code. Do not connect an AI as an
administrator if you rely on them.

### The rest of the toolbox

- **Read-only mode** — one switch blocks every write tool for all AI clients.
- **Per-connection scopes** — read-only and/or a list of models, chosen on the
  OAuth consent screen or set per API key (**MCP > Connections**).
- **Policies** — ordered allow / deny / guardrail rules by connection, model
  and operation, with per-field deny, a dry-run mode, a simulator replaying
  recorded traffic, and an optional deny-by-default. Rules also apply to the
  models a call reaches through relational paths and nested writes.
  OAuth connections are identified as `token:<id>`, stable across token
  refreshes; API keys as `apikey:<id>`.
- **Data privacy** — mask fields (and the fields derived from them) in
  what the AI reads. Masked fields are left out of exports, and cannot be
  filtered, sorted or aggregated on; reports of a model with masked fields
  are refused.
- **Quotas** — daily call and write budgets per connection.
- **Activity** — the audit trail of every call (list, graph, pivot, CSV/JSONL
  export), with configurable retention and an optional monthly e-mail digest.
- **Alerts** — detectors for mass reads, export spikes, repeated denials and
  off-hours activity; a connection can be suspended from an alert.

## Privacy

The module collects no data and contacts no external service.

## Repository layout

Odoo-ecosystem convention: **one branch per Odoo series** — no `main`.
Install from the branch matching your Odoo version:
[`18.0`](../../tree/18.0) · [`19.0`](../../tree/19.0) · [`20.0`](../../tree/20.0)

**Odoo 20.** The `20.0` branch is for Odoo 20 Community. Odoo 20 Enterprise
has its own MCP server (module `ai_mcp`, installed with the AI app) on the same
`/mcp` address: the two modules are declared incompatible, and Cledoo MCP
stays off if it finds Odoo's server. Odoo 20 also requires PostgreSQL 16.

The test suite runs with `--test-tags /cledoo_mcp`.

## License

[LGPL-3.0-or-later](LICENSE) — the same license as Odoo Community.
Copyright (c) 2026 Cledoo.
