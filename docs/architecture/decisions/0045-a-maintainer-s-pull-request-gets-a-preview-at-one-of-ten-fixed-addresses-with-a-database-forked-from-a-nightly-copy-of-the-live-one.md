# Decision 0045 — A maintainer's pull request gets a preview at one of ten fixed addresses, with a database forked from a nightly copy of the live one

**Status:** Proposed. Built and running since 2026-12-06, except sign-in and terrain on a preview, which wait on steps of the owner's. The trial changed parts of this record, and it stays Proposed until the owner has read them.

**Current architecture:** [infra/README.md, "Previews"](../../../infra/README.md#previews).

<!--
Status words and their meaning: see README.md § Status legend.

This record is immutable once accepted. Only the Status line and the
Current architecture link change. When the code moves, edit the area doc.
When the decision changes, write a new record and archive this one:
  uv run docs/scripts/doctool.py archive docs/architecture/decisions/NNNN-<name>.md

Write the body in past tense, as the state at decision time. While this is
Proposed, open the Context with one line on what the code does today.
-->

**TL;DR.** In the context of a site with one deployment, where a change could be tried only on a developer's machine or after it was live, facing the wish to try a pull request on the whole site with real data before it lands, we chose ten permanent preview apps at fixed `fly.dev` names, each given the pull request's build and a Postgres of its own on a fork of a volume refilled each night with the whole live database, to achieve a preview that behaves as the live site does and can't change it, accepting that previews hold a copy of everything the live database holds and that ten can run at once and no more.

## Context

When this was written none of it was built. The site had one deployment, `openantiquity` on Fly, and its deploy workflow ran by hand from `main`. A trial that day made a database app and one preview app on Fly, and both were removed once it had measured what it could.

The owner asked on 2026-12-05 for a pull request by a maintainer to deploy a preview of the whole site. Changes to how findings are shown, edited and combined were coming, and those are hard to judge from tests alone.

Fly publishes a [guide to review apps](https://fly.io/docs/blueprints/review-apps-guide) and an [action](https://github.com/superfly/fly-pr-review-apps) that makes an app for each pull request and destroys it when the pull request closes. It didn't fit as it was:

- It attached only unmanaged Fly Postgres, with `flyctl postgres attach`. The site ran on Managed Postgres with PostGIS.
- It set secrets with `flyctl secrets import`, which the runbook had found strips a pair of quotes from around a value.
- It needed a token for the whole organisation, to create and destroy apps. The only token GitHub held could deploy to the web app alone, from `main` alone, so that the jobs app and Defra's login were out of GitHub's reach (Decision 0018, point 7).
- Neither page said anything about sign-in. Google matches a redirect address exactly and takes [no wildcard](https://workos.com/blog/google-oauths-strict-redirect-uri-matching), so a preview at a new address each time couldn't offer Google sign-in.

What a trial on Fly found the same day is in [the spike](spikes/pull-request-previews-on-fly.md). The findings this decision rests on:

- A Managed Postgres login has one of three roles for the whole cluster. A preview given a login there could read and write the live database.
- PostGIS ran on a plain machine with a volume, at the live versions.
- A volume on a small machine took 16 MB a second, Fly's ceiling for its size. Copying a database the size of the live one would have taken about eight minutes.
- Forking a volume took 20 seconds, and a database ran on the fork within a minute.
- A fork of the live cluster had to be a Basic cluster, the price of the live database again.
- A dump of the live database piped straight into a restore lost its connection after eight minutes. A dump to the copying machine's own disk took three minutes, and the restore from it thirteen, with every table's count the same on both sides.
- A shared processor on Fly was held to a sixteenth of a core after a few minutes of work, so a restore into a small machine would have taken hours. On a machine with a processor of its own it took the thirteen minutes above.
- Fly's proxy started a stopped machine when a connection came for it on the organisation's private network, in 13 seconds. A fork of a stopped machine's volume gave a database that needed no recovery. A fork taken while the nightly copy was restoring had the copy's log to replay, about 1.8 GB, at a rate that would have taken hours.
- An app's name was free for any Fly customer from the moment the app was destroyed.

On that day the live database was 7.8 GB, of which the record index was 7.4 GB. It held two accounts, one email address, 30 findings and no photos. The owner was the only person with write access to the repository.

## Decision

1. Previews ran in ten apps, `openantiquity-preview-01` to `openantiquity-preview-10`, in the organisation `openantiquity`, in London. The apps were kept in existence whether or not a preview ran in them. A preview answered at its app's `fly.dev` name, and at no name under `openantiquity.org`.
2. A pull request from a branch of the repository itself took the lowest-numbered free app when it was opened. It was deployed there again when it changed. When it closed it gave the app up: the preview's machines and its database were removed, and the app stayed. A pull request from a fork got no preview. When all ten were taken, the pull request was told so.
3. Each preview had a Postgres machine of its own, at the live database's versions of PostgreSQL and PostGIS, on a fork of a template volume. A fork was taken only while the template's machine was stopped, so a pull request opened during the nightly copy waited for the copy to end. No preview connected to the live Managed Postgres cluster.
4. The template held a copy of the whole live database, made again each night, with nothing left out. An app of its own made the copy, and it held a login that could only read the live database, and no other secret of the site's. It dumped the database to its own disk and restored from there, so the live server was busy for the minutes of the dump and no longer. Previews sent no mail.
5. A preview read elevation from the live bucket with a key that could only read it. It kept its rendered tiles and its photos in a bucket that previews shared and the live site never read.
6. Sign-in on a preview was by Google and OpenStreetMap, through clients registered for previews alone, each with the ten callback addresses.
7. GitHub held a deploy token for each preview app and one for the app that held their databases. It held no token for the organisation, the live app, the jobs app or the app that copied the live database.
8. A preview said on every page that it was one, and told search engines not to index it.
9. The previews' Postgres machines were small, because few people would use a preview at once. The template's machine had a processor of its own, and slept except while the nightly copy used it: the copy woke it over the private network and stopped it when done.
10. What previews cost was judged by its rough size, a few pounds a month for each open preview, and not held to an itemised estimate.

## Alternatives considered

- **Fly's review-apps action as it stood** — rejected for the four reasons in the Context.
- **An app made for each pull request and destroyed when it closed** — rejected because a destroyed app's name is free for anyone, and a preview's address is registered with the sign-in providers as a place to send people back to. It also gave each preview a new address, which Google can't be told about in advance.
- **Ten names under the project's own domain**, the owner's first thought for fixed addresses — rejected for two reasons. A certificate for each launch would count against a weekly limit for the domain. The usual way round that is a [router app with a wildcard certificate](https://community.fly.io/t/how-to-use-fly-replay-with-a-wildcard-ssl-certificate/15074), one more thing to build and run. And the sign-in flow's cookies carry no `__Host-` prefix, so a page under `openantiquity.org` running code nobody had reviewed could set one that the live site is sent. A `fly.dev` name is a site of its own to a browser.
- **A token for the whole organisation in GitHub** — the owner leaned to it at first, judging Defra's login a secret of low value and the wider reach a small cost for a sole maintainer. It was set aside once the ten apps were permanent, because nothing was then left that needed to create an app. A token for each app does the same work and leaves GitHub unable to deploy to production.
- **A relay through the live site for sign-in**, as [Better Auth's OAuth Proxy](https://better-auth.com/docs/plugins/oauth-proxy) does — rejected because it is new code in the part of the application where a mistake costs most.
- **A password in front of each preview, or no public address at all** — not chosen. An open address with the providers' sign-in needed no change to the application and worked on a phone.
- **Databases for previews in the live cluster** — rejected because its logins are for the whole cluster. The owner thought it acceptable at the site's size that day and preferred the simplicity of keeping previews apart.
- **One Postgres server for all previews, with a database copied from a template for each** — rejected after the trial, because a copy took minutes at the volume's ceiling and a fork took one.
- **A template whose machine ran all the time** — rejected after the trial. On a small machine the nightly restore would have taken hours, and a machine fast enough would have been paid for all day to work for twenty minutes of it.
- **A fork of the live cluster for each preview** — rejected on cost. It needed no nightly copy and no template, and it gave each preview the live database's own engine.
- **A second Managed Postgres cluster for all previews** — rejected on cost, and it had no fork for each preview.
- **A snapshot with something cut**: public records only, or everything but sessions, sign-in links and email addresses — rejected by the owner. Previews are for working on findings, so they need what members have written. A cut removes something that could be tested, and should be made only when it is strictly necessary. Nearly all of the database can be read from the site, and what can't was the owner's own.
- **One copy of the record index shared by every preview** — put off. The index is 95% of the database and the web app never writes it, so sharing it would make a new preview's database a matter of seconds. It is a real change to how the application finds records.

## Consequences

- A preview has the live site's engine, its data up to a day old, and its sign-in. The owner signing in on a preview lands in their own account with their own findings.
- A preview's database is thrown away when its pull request closes. Nothing made on a preview reaches the live site.
- Previews hold a copy of everything in the live database, including what the site serves to nobody or only to its owner: email addresses, the link between an account and its sign-in identity, age bands, reports, the moderation log, private investigations, notifications and hidden items. They run code nobody has reviewed, at a public address. This was accepted while every account was the owner's.
- At most ten previews run at once. Each open one costs a small machine and a volume the size of the template's.
- The whole live database is read once a night, for about three minutes.
- The previews, their databases and the template share one password and the organisation's private network. Code in one preview can read and change another preview's database, and the template while its machine runs. It can't reach the live database, which needs a login no preview holds, and the live app refused a preview's connection on the private network when one was tried.
- The workflow runs the pull request's own copy of the previews script with all eleven tokens. Anyone who can push a branch to the repository can therefore use the database app's token to read the template, a copy of the whole live database, and can take or free any preview. This was accepted while the owner was the only person who could push.
- There is more to run: the template, the app that copies into it, ten apps, eleven tokens and two sign-in clients.
- Code nobody has reviewed can read the elevation bucket, which is open data, and holds the preview sign-in clients' secrets. It holds nothing of production's.

## Walk-back options

- **Before anyone but the owner has an account** — either the privacy notice says that copies are made for testing, or the nightly copy leaves out what the site serves to nobody. The owner agreed to revisit it then.
- **Before anyone but the owner can push a branch** — the `preview` environment asks for the owner's approval before a run reads its tokens, or the workflow runs the script from `main` and only builds the pull request's code.
- **If ten is too many or too few** — the number of apps is a list in one script and one setting at each sign-in provider.
- **If the nightly copy loads the live database too much** — copy the record index weekly, after the source refresh that changes it, and the rest nightly.
- **If a minute for a new preview's database is too long** — share one copy of the record index, as the last alternative describes.
- **If previews must be kept from each other, or off the organisation's private network** — a password for each preview's database, set when its fork starts, and a Fly network of their own for the preview apps. The second means making the apps again, which is cheap only until the sign-in providers hold their addresses.
- **If a preview must match production's engine exactly** — fork the live cluster for it, at the price of a Basic cluster while it runs.

## Links

- [`spikes/pull-request-previews-on-fly.md`](spikes/pull-request-previews-on-fly.md) — what the trial measured
- [Decision 0018](0018-hosting-moves-to-fly-io-with-managed-postgres-and-tigris.md) — hosting on Fly, and Defra's login kept from the public service
- [Decision 0020](0020-sign-in-providers-pictures-are-not-shown.md) and [Decision 0002](0002-accounts-required-to-save.md) — sign-in by provider
- [Decision 0025](0025-spend-on-fly-is-watched-by-hand-each-week-and-bounded-by-limits.md) — how spend is watched
- [`../../plans/pull-request-previews.md`](../../plans/pull-request-previews.md) — the order of the work
