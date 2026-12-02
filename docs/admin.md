# The admin service

`admin/` is a small Cloudflare Worker (TypeScript, Hono, D1). The agent sends it finished stories with `radar push`; a person reads the ones that need a check, edits them if needed, and approves or rejects them. The screen is in Turkish.

The Worker stores stories, lets you review them, and serves the published ones to the public site through a read-only endpoint (see [Public read endpoint](#public-read-endpoint)). The site is described in [site.md](site.md). The daily job sends its own notice after pushing (see [automation.md](automation.md)); the Worker also mails the owner when stories wait for review (see [Mail to the owner about waiting stories](#mail-to-the-owner-about-waiting-stories)).

## What it stores, and what it does not

It stores, per story: the category, status, the reasons the agent gave for sending it to review, the score and risk flags, the fact card, the source links, the Turkish and English title, summary and story line (stored as `dev_line`; the screen calls it "Neden önemli", why it matters), and a small history of decisions (who did what, when, with an optional note).

It does not store: the fetched source articles, the agent's prompts or model output, the spend ledger, or any API key. Those stay in the agent's local SQLite file.

Apart from stories it stores the starts of the daily run made from the run page, and, once the newsletter is in use, its readers' e-mail addresses (see [The e-mail newsletter](#the-e-mail-newsletter)).

## Story lifecycle

| Action | From | To | Rules |
| --- | --- | --- | --- |
| Edit ("Kaydet") | `review` or `published` | same status | Marks the story as edited. Needs the story's current version. |
| Save and approve ("Kaydet ve onayla") | `review` | `published` | Saves the form's text if it differs from the stored story, then approves. Every text must be within the publish limits and the "I checked the source" box ("Kaynağı kontrol ettim") must be ticked. Refused, and the story expired, if it is 72 hours old or more. |
| Reject | `review` | `rejected` | |
| Unpublish | `published` | `rejected` | A note is required. |
| Restore ("Geri al: kuyruğa döndür") | `rejected` | `review` | Undoes a rejection or a take-down. Needs the story's current version. Refused once the story's 72 hours have passed; the story then stays rejected and the page says why. Recorded in the history as "Kuyruğa döndürüldü" with who did it. |
| Expire | `review` aged 72 hours or more | `expired` | Hourly, and whenever the queue is opened. Each story is expired in its own transaction (decision and history row together); a story whose history row cannot be written is skipped and logged, and the others still expire. |

The 72 hours run from the moment the agent wrote the story, not from its arrival here, so a story that was pushed late arrives with less time left for review.

`expired` is final, and so is `rejected` once its 72 hours have passed. A restored story keeps its original deadline. Publish limits: title 90, summary 320, story line ("Neden önemli") 200 characters. The agent may send longer text (up to 300, 1000 and 600); a story over the publish limits must be shortened by hand before it can be approved.

Save and approve is two guarded steps: first the edit is saved (and the story marked as edited), then the story is approved. If the second step is refused, for example because a text is over the publish limit, the edit stays saved and the story stays in review; the screen says so, and you can shorten the text and try again. If the form has not changed anything, nothing is saved and the stored text is approved. Approve never saves anything on a story that is not in review. Human edits are not re-checked by the fact check: the verifier ran on the agent's text only.

## The review screen

- **Next story after a decision.** After an approval (also "Kaydet ve onayla") or a rejection, the screen opens the next story waiting in the queue, in queue order, and says what happened ("Onaylandı. Sıradaki haber." or "Reddedildi. Sıradaki haber."). After the last one in the queue it goes back to the first one you skipped; when nothing waits, it shows the queue with "Hepsi tamam." (all done). The next story ignores any search you had typed.
- **Where you are.** A story page shows its place in its list ("3 / 7") with "← Önceki" and "Sonraki →" links. Opened from today's edition, it steps through the edition instead.
- **Search and categories.** The queue has a search box over the Turkish and English titles and a row of category chips. Every word you type must appear in the same title. Case does not matter for Turkish letters either: a word is looked for as typed and in its Turkish lower-case, upper-case and capitalised forms, so `şifre` finds "Şifre" and `istanbul` finds "İstanbul" (a title that mixes cases inside a word, such as "şİfre", is found only by plain Latin letters' case folding). Only the first ten words are used; with more, the results line shows the ten it searched for and says the rest were ignored. The address carries `q` and `cat`, the tabs and page links keep them, and "Temizle" clears them. The search works without scripts.
- **Status strip.** Over the waiting list: how many stories wait, how many were published today (Istanbul day), how long the oldest has waited, and how long until the next one expires (in the warning colour under 6 hours). A waiting story with under 6 hours left has the warning colour on its card's edge too.
- **Today's edition ("Bugün" tab, `/admin/edition`).** The stories published today in the order the site shows them (newest first), each with its time, category and a "Yayından kaldır…" disclosure holding the take-down form (a reason is still required). After a take-down from here you come back to the edition.
- **Keyboard.** `j` and `k` move down and up the list and `Enter` opens the selected story; on a story `n` and `p` go to the next and previous story, `a` moves to the approve button and `r` to the rejection note; `?` opens the list of shortcuts ("Klavye: ?" at the bottom of the page). Keys do nothing while you type in a field, while an input method is composing a character, or while you hold Ctrl, Cmd or Alt, and no key approves or rejects by itself: you still press the button.
- **On a phone** (640 px wide or less) the tabs and category chips scroll sideways, and the approve bar is fixed to the bottom of the screen with large buttons ("Kaydet", "Reddet…" and "Kaydet ve onayla"; "Reddet…" only takes you down to the rejection card, where the "Reddet" button decides); the page leaves room under it so it never covers the last field.
- **Field counters.** Every edit field, the try link and the notes show a live count against their limit, counted as the server counts (spaces at the ends left out), in red when over. Nothing is blocked by the page: the server decides.

- **Notes on a published story.** A story the agent published can carry findings that did not hold it (see "What sends a story to a human" in [methodology.md](methodology.md)). They are shown the same way, under "Otomatik denetimin notları" instead of "Neden onay bekliyor".
- **Reasons are readable.** The agent writes the reasons it sent a story to review as short English strings. Where their shape is known (a risk flag, a text that is too long, a check on a named field) the screen shows them in Turkish, with a label for the kind of reason. Anything else is shown exactly as written and marked as English.
- **The source link.** The link to the story's main source sits in the action bar next to the buttons, so you can open it while deciding.
- **Unsaved changes.** When you have typed something that is not saved, the screen says so ("Kaydedilmemiş değişiklik var") until you save or leave.
- **When the story changed elsewhere.** If someone else saved the story first, the save is refused. For a story that is still open to the action you were taking, the text you typed stays in the form, the form takes the story's current version, and the message says that saving now will overwrite the other change. Nothing is overwritten until you save again.
- **Confirmations.** After a save, an approval, a rejection, a take-down or a restore the next page says what happened ("Kaydedildi.", "Haber yayınlandı.", "Haber reddedildi.", "Haber yayından kaldırıldı.", "Haber kuyruğa döndü.", and on the next story "Onaylandı. Sıradaki haber." or "Reddedildi. Sıradaki haber."); after a run is started from the run page, "Çalıştırma başlatıldı." The redirect carries a `done` hint in the address; only those eight known values (`saved`, `approved`, `rejected`, `unpublished`, `restored`, `next_approved`, `next_rejected`, `dispatched`) show a message, and anything else shows nothing. With scripts on, the hint is then removed from the address, so a refresh does not repeat the message.
- **Header.** The Radar mark (the three echo arcs) and "Radar Onay" lead back to the queue. On the right are "Çalıştır" (the run page, below) and "Site ↗", which opens the live site (`https://radar.ozkanyusuf.com`, a constant in `admin/src/views/layout.ts`) in a new tab. The signed-in address sits under them on a phone and next to them from 640 px.
- **Tabs and status strip.** The five lists are an underlined tab bar with a count on each. On a phone the bar scrolls sideways; with scripts on, it fades at an edge that has more tabs behind it, and the current tab is scrolled into view. The status strip over the waiting list is one panel of four cells (two by two on a phone).
- **"Sitede görünüm" (how it looks on the site).** On a story that can still be edited, a preview shows the Turkish and English title, summary and "Neden önemli" line roughly as the site draws them. It follows the form while you type.
- **Save key.** Ctrl+S (Cmd+S on a Mac) saves the form, like the "Kaydet" button. It sends the form once; pressing it again while the save is on its way does nothing.
- **Tab title.** The browser tab's title starts with the number of stories waiting for review, for example `(2) Bekleyen · Radar · Onay`, and has no number when none is waiting.
- **Empty queue.** When nothing is waiting, the review queue shows the Radar mark above "Hepsi tamam." (all done) and "Bekleyen haber yok." (no stories waiting), with a link to today's edition ("Bugünkü baskıya bak"). A search that finds nothing says "Aramaya uyan haber yok." instead, and the other tabs say "Bu listede haber yok."
- **When an automatically published story goes live.** `published_at` of a story the agent published is the moment the admin service received it, not the moment the agent created it, so editions on the site follow arrival.

## Running the agent from here ("Çalıştır", `/admin/run`)

The run page starts the daily workflow (`.github/workflows/daily.yml`, see [automation.md](automation.md)) on GitHub Actions without opening GitHub. **This has not been run against the real GitHub API.** Every test answers GitHub's two endpoints with a fake, and the page was looked at only against a local Worker whose GitHub calls were replaced by canned answers. Expect to check it on the first real use.

**What you choose.** A mode, and how many stories:

| Mode | Form value | Workflow input `mode` | Agent flag | What the run does |
| --- | --- | --- | --- | --- |
| Normal | `normal` | `normal` | none | The same as the morning run: collect, write, publish what passes the checks, send the rest to review. |
| Hepsi onaya | `review_all` | `review_all` | `--review-all` | Collect and write, but publish nothing by itself: every new story waits in "Bekleyen". A story that would have been published carries the reason "Hepsi onaya istenen bir çalıştırmadan: kendiliğinden yayınlanmadı." |
| Yalnızca topla | `collect_only` | `collect_only` | `--collect-only` | Read and store the sources only: no model call, no cost, no story, no push. The state is still saved. |

"Haber sayısı" is "Varsayılan (8)" or 1 to 8, sent as the workflow input `max_stories` ("" for the default). It is the cap for the Istanbul day's edition, not a number of extra stories: stories already written today count against it, so after a full morning run a "Normal" run with 3 writes nothing new. It is ignored (sent empty) for "Yalnızca topla". The daily spend cap applies to every run alike. Both fields come from closed lists and are checked on the server (zod); nothing typed is passed on.

**When it refuses.** The page reads the workflow's last 8 runs from GitHub each time it opens. A new run is refused, with the reason on the page, while one of them is queued or in progress; when the list cannot be read (a running job cannot be ruled out); and for 5 minutes after the last start from here that did not fail (GitHub can take a few seconds to list a new run). The cool-down check and the row that records the start are one SQL statement, so two taps at once start one run. A start that failed does not hold the next one back.

**What it shows.** "Son çalıştırmalar": each recent run's state (Kuyrukta, Çalışıyor, Başarılı, Başarısız, İptal edildi, Atlandı, Süre aşıldı), its mode and story count (read from the run's title, see below), when it started (Istanbul time), whether it was scheduled or started by hand, who started it, how long it took, and a link to the run on GitHub. A skipped run usually means `RADAR_ENABLED` is not `true`, and the page says so. "Buradan başlatılanlar": the last 10 starts from this page with who, when, the options and the outcome (Başlatıldı, Başlatılamadı with the reason, or Sonuç bilinmiyor when the Worker stopped before GitHub answered).

**What is recorded.** Migration `0004_run_dispatches.sql` adds the table `run_dispatches` (who, when, mode, story count, outcome `pending`/`dispatched`/`failed`, the failure's name, when GitHub answered) and an index. It only adds, so the previous code keeps working on a migrated database. The row is written as `pending` before GitHub is called and completed with GitHub's answer; a failed start leaves a notice on the page ("Çalıştırma başlatılamadı. …") and a row marked `failed`. GET never writes.

**Security.** The page and the form are under `/admin`, so Access sign-in and the `Origin` check apply as for every other form. The Worker calls only `https://api.github.com` (the runs list and the `dispatches` endpoint of `daily.yml`), with an 8-second timeout and without following redirects. The token is sent in the `Authorization` header only: it is never rendered, logged, put in a redirect or in a message. GitHub's answers are never shown as they came: a failure becomes one of five known outcomes (the key was refused or lacks permission; repository or workflow not found; GitHub refused the request, for example inputs the workflow on `main` does not declare; rate limit; unreachable or too slow), and a run is rebuilt from checked fields, with its link built from `GITHUB_REPO` and the run's numeric id rather than from the address GitHub sent. All output goes through the same escaping as the rest of the screen.

**Without the settings** the page says "Buradan çalıştırma kurulu değil." and offers no form; the history is still shown, and nothing else changes.

### Setting it up

1. Create a fine-grained personal access token on GitHub (Settings, Developer settings, Personal access tokens, Fine-grained tokens): resource owner your account, **Repository access: Only select repositories**, the one repository (`ysfzkn/radar-ai-news`), **Repository permissions: Actions: Read and write** (Metadata: Read-only is added by GitHub automatically). Nothing else. Give it an expiry date and note it.
2. Store it in the Worker as a secret: `npx wrangler secret put GITHUB_DISPATCH_TOKEN` in `admin/`, and paste the token when asked. It is never written to a file.
3. `GITHUB_REPO` is not a secret. It is passed at deploy time by the `deploy` script in `admin/package.json` (`--var GITHUB_REPO:ysfzkn/radar-ai-news`, next to the Access values); a fork changes it there. It is not in `wrangler.jsonc`, which local development and the tests read.
4. Apply the migration, then deploy: `npx wrangler d1 migrations apply radar --remote`, then `npm run deploy`.
5. The workflow is started on `main`, so `main` must have the version of `daily.yml` that declares the `mode` input. Every start sends `mode`, "Normal" included, so until that version is merged GitHub refuses every start and the page says GitHub did not accept the request.

To try it locally, add both to `admin/.dev.vars`; the page then calls the real GitHub API with that token.

### The nightly start

GitHub's own cron for `daily.yml` starts hours late, so the Worker's hourly job starts the run itself (`src/nightly.ts`). With `GITHUB_DISPATCH_TOKEN` and `GITHUB_REPO` set, each job between 00:00 and 04:59 Istanbul time reads the workflow's last 8 runs and looks at those created since Istanbul midnight: if one is queued, running or has succeeded, it does nothing; if 3 have finished without success (failed, cancelled, skipped or timed out), it gives up for the night and logs one line; otherwise it starts a "Normal" run with the extra input `once: "true"`, with which the agent skips the run when today's already succeeded. So the run starts at about 00:17 and is retried hourly until 04:17 if it failed. The start goes through the same record and 5-minute cool-down as the run page and shows there as started by "zamanlayıcı". If GitHub's list cannot be read, nothing is started that hour. Starts from the run page do not send `once`, so they work whatever version of the workflow is on `main`; the nightly start needs the version that declares `once`, or GitHub refuses it (recorded as failed).

## Mail to the owner about waiting stories

The hourly job mails the owner when stories wait in review (`src/notices.ts`), only between 07:00 and 21:59 Istanbul time. When a story waits that arrived after the last such mail (or no mail was ever sent), it sends "Radar · N haber onayını bekliyor": the night's stories are announced at 07:17, and a story pushed later in the day within the hour. Otherwise, at 07:17, 12:17 and 17:17, while anything still waits, it sends a reminder ("Hatırlatma"). The mail has the Turkish titles of up to 10 waiting stories (newest first, escaped), a link to `/admin`, and the line about the newsletter (below). It is sent with an idempotency key from its kind, the Istanbul day and hour, and recorded in `admin_notices` (migration `0006_admin_notices.sql`: kind, when, how many waited, the newest story's arrival) only after Resend accepted it; a refused mail is tried again the next hour. The log has the kind and the count, never an address.

It goes to `ADMIN_MAIL_TO` (a secret, comma-separated addresses), or, without it, to the sign-in allowlist `ADMIN_EMAILS`; it also needs the newsletter's mail settings (`RESEND_API_KEY`, `MAIL_FROM`, `PUBLIC_URL`). Without a recipient or those, no such mail is sent. To set it up: `npx wrangler secret put ADMIN_MAIL_TO` in `admin/`, and apply the migration before deploying: `npx wrangler d1 migrations apply radar --remote`, then `npm run deploy`.

## Sign-in

Cloudflare Access sits in front of `/admin*`. The Worker does not rely on that alone: it verifies the Access token itself (RS256 signature, issuer and audience) and answers 401 if it is missing or invalid. If `ADMIN_EMAILS` (comma-separated) is set, only those e-mail addresses get in; anyone else gets 403.

It fails closed. If sign-in is not configured, the answer is 503, not an open page. The one exception is development: with `DEV_NO_AUTH=1` set and a request to `localhost`, `127.0.0.1` or `[::1]`, the check is skipped. It works nowhere else.

Every `POST` must also carry an `Origin` header equal to the request's own origin, otherwise it is refused with 403. Admin pages are sent with `Referrer-Policy: same-origin`: with `no-referrer`, browsers send `Origin: null` on form posts and every click would be refused. A `POST` with `Origin: null` is still refused.

The screen is light only: there is no dark theme and no theme switch. It works with scripts off; the script only adds the live counters, the keyboard shortcuts, the unsaved-changes notice, the live preview, the save key and the fading edge of a sideways-scrolling row. Lists show 50 stories per page, with "Sonraki sayfa" (next page) and "Önceki sayfa" (previous page) links; the address takes `?page=N`.

## Public read endpoint

`GET /api/stories` is public and needs no sign-in. It returns only `published` stories and only what a reader sees: no reasons, score, fact card, history or e-mail addresses. It is what the static site reads at build time. It leaves out sources without a name and any language with an empty text, and does not return a story that has no usable language left. Parameters, response shape and paging are described in [site.md](site.md#the-public-read-contract-version-1). Responses carry `Cache-Control: public, max-age=60`. Migration `0003_public_feed_index.sql` adds an index on `(status, published_at DESC, uid)`, the endpoint's filter and order. The page cursor's `published_at` is also bound as `published_at <= ?`, so the planner seeks into the index at the cursor instead of reading every newer row; a call, with or without a cursor, reads about the rows of its page. Tests check with `EXPLAIN QUERY PLAN` that the query searches the index with a range and needs no sort, and that paging through stories with equal `published_at` returns each once. Not limited by this: anyone can call the endpoint, and the Worker has no rate limit or edge cache of its own.

## The e-mail newsletter

> **Status:** switched on on 2026-11-23: migration `0005_subscribers.sql` is applied to the live database, the live Worker has the Resend key, and the site's form is open (`OPEN_BY_DEFAULT` in `site/src/lib/newsletter.ts`). One confirmation mail was accepted by Resend for its test address (`delivered@resend.dev`). Not yet seen: a mail in a real inbox (how it looks in real mail clients, whether it lands in spam) and a daily mail, which has never been sent.

A reader gives an e-mail address on the site's subscribe page, confirms it from a mail, and then gets each day's edition by mail once, in Turkish or English. Mail is sent through [Resend](https://resend.com)'s HTTP API.

**What is stored.** One row per address in `subscribers`: the address (trimmed, lower-cased), the language, `pending` or `confirmed`, a random 64-hex token, when it was created and confirmed, when and how often a confirmation mail went out, and the day of the last edition mailed. No IP address, no name, nothing about opening or clicking. A pending row is deleted 7 days after it was created (the hourly job does it); leaving deletes the row at once.

**The addresses.** All are public and none uses a cookie.

| Address | What it does |
| --- | --- |
| `POST /api/subscribe` | The site's form (`email`, `lang`, and a trap field `website`). Stores the address as pending, mails the confirmation link, and sends the reader back to the site's subscribe page with `#mail-sent`, `#mail-invalid`, `#mail-later`, `#mail-error` or `#mail-closed` at the end of the address; the page shows the notice with that id. A form body over 4 kB is refused. |
| `GET /api/subscribe/confirm?token=…` | The link in the confirmation mail: a page with one button. |
| `POST /api/subscribe/confirm?token=…` | The button: the address becomes `confirmed`. |
| `GET /api/unsubscribe?token=…` | The link under every daily mail: a page with one button. |
| `POST /api/unsubscribe?token=…` | The button, and a mail client's own one-click unsubscribe (the daily mail carries `List-Unsubscribe` and `List-Unsubscribe-Post`, RFC 8058): the row is deleted. |

A change needs a `POST`, so a mail scanner that opens every link in a mail neither confirms an address nor removes a reader. The pages are served by the Worker in the site's look, without script, with `Cache-Control: no-store` and `Referrer-Policy: no-referrer` (the token is in their address).

**Limits, instead of a captcha.** The form never says whether an address is already on the list: a confirmed address, and a pending one that has had its mails, get the same "check your inbox" answer and no mail. One pending address gets a confirmation mail at most every 10 minutes and at most 3 in all. All addresses together get at most 20 confirmation mails an hour and 60 a day; past that the form says to try later. A filled trap field gets the usual answer and nothing is stored. These limits are counted in the database, not per visitor: someone who fills the form with many addresses can use up the hour's 20 mails and keep real readers waiting, and each of those addresses gets one unwanted confirmation mail.

**The daily mail.** The hourly job (`17 * * * *`) calls `sendDaily` (`src/daily.ts`). It sends when all of these hold: sending is set up; it is between 07:00 and 22:00 in Istanbul; at least one story was published today (Istanbul day); and a confirmed reader has not been mailed today's edition. One more hold: while a story that arrived today (Istanbul day) still waits in review, the mail waits too, until 20:00 (`HOLD_UNTIL_HOUR`); from 20:00 it goes with the published stories only. A reader is marked once mailed, so without this hold a mail sent before the approvals would leave the approved stories out for good; an approved story gets its `published_at` when it is approved and so joins today's edition. A story from an earlier day that still waits does not hold the mail. So the mail goes out with the first hourly job after 07:00 that finds stories and nothing from today waiting, a reader who confirms later the same day gets that day's edition within the hour, and a day without stories has no mail. Stories published after a reader was mailed are not mailed to them. The mail holds the day's stories in the site's order, with the edition's number counted as the site counts it, and is rendered once per language (`src/email.ts`); only the leave link differs between readers. Readers are sent to Resend in batches of 50, at most 4 batches per job (200 readers an hour); a reader is marked only after Resend accepted their batch, and the batch's idempotency key is the same for the same readers, stories and day, so a job that sent but could not mark does not send twice. If Resend refuses a batch, nobody in it is marked and the next job tries again. The log has counts and the name of a failure, never an address or Resend's answer. Bounces and spam complaints are not read back from Resend: an address that bounces stays on the list.

**The mails** are tables with inline styles: no image, no web font, no script and no remote resource, so nothing can report an opening, and every link goes straight to its address. To look at them, `node --experimental-strip-types scripts/mail-preview.mjs` in `admin/` writes both mails in both languages, from the live stories, to `dev-notes/mail-preview/` (it sends nothing).

**The readers page** (`/admin/subscribers`, "Aboneler" in the header; behind the same sign-in as the rest of `/admin`) shows how many readers are confirmed and how many are waiting, the confirmed readers by language, the latest edition mailed and to how many, and every address, newest first, a hundred to a page: its state, language, when it was added and confirmed, and the last edition mailed to it. Tokens are never shown. "Sil" opens a confirmation and its button deletes the reader, exactly as leaving the list does; who was deleted is not recorded anywhere. The page warns when the Worker cannot send (key, sender or its own address missing). "Latest edition mailed" is read from the readers' own marks, so readers who have left since are not counted. This page has been tried on a local database only: it is not on the live Worker until the next deploy.

### Setting it up

1. At Resend, add and verify the domain mail is sent from (`radar.ozkanyusuf.com` for this project: add the DNS records Resend shows, at the domain's DNS host), and keep the domain's open tracking and click tracking off, or the site's and the mails' "no tracking" lines stop being true.
2. Create a Resend API key with sending access only and set it as a secret: `npx wrangler secret put RESEND_API_KEY` in `admin/`.
3. The sender's address and the Worker's own address are not secrets; the `deploy` script in `admin/package.json` passes them (`--var MAIL_FROM:bulten@radar.ozkanyusuf.com --var PUBLIC_URL:https://…workers.dev`). `MAIL_FROM` is a bare address on the verified domain (the mails show it as "Radar"); `PUBLIC_URL` is an https origin, used for the links inside a mail. Optional: `MAIL_REPLY_TO` (where replies go; without it a reply goes to the sender's address, which nobody reads) and `SITE_URL` (the site's origin, if it is not the live site).
4. Apply the migration and deploy: `npx wrangler d1 migrations apply radar --remote`, then `npm run deploy`.
5. Subscribe with your own address by posting the form to the Worker, confirm from the mail, and wait for the next daily mail.
6. Only then open the form on the site: set `OPEN_BY_DEFAULT` to `true` in `site/src/lib/newsletter.ts` and publish the site.

Until the key, `MAIL_FROM` and `PUBLIC_URL` are all set, nothing is ever sent: the form answers `#mail-closed` and the hourly job skips the mail.

## Ingest contract (version 1)

`POST /api/ingest` with `Authorization: Bearer <INGEST_TOKEN>` and a JSON body of at most 256 KB:

```json
{
  "version": 1,
  "stories": [
    {
      "uid": "32 lowercase hex characters",
      "category": "protocol",
      "status": "review",
      "reasons": ["en.summary: number 40% not in source"],
      "score": {"relevance": 5, "novelty": 4, "usefulness": 4, "total": 4.4, "risk_flags": []},
      "fact_card": {"what": "...", "who": ["Google"], "numbers": [], "versions": ["1.0"], "try_url": null},
      "source_url": "https://example.com/post",
      "source_count": 4,
      "sources": [{"name": "Example Blog", "url": "https://example.com/post", "tier": 1}],
      "created_at": "2026-11-20T05:00:00+00:00",
      "texts": {
        "tr": {"title": "...", "summary": "...", "dev_line": "..."},
        "en": {"title": "...", "summary": "...", "dev_line": "..."}
      }
    }
  ]
}
```

Rules: 1 to 20 stories per request; `status` is `review` or `published`; `category` is one of `protocol`, `model`, `framework`, `tooling`, `research`, `security`, `industry`, `policy`; at most 20 `reasons` of 300 characters; `who`, `numbers` and `versions` at most 30 entries of 200 characters; `what` at most 1000; 1 to 30 `sources`, `name` at most 100, `tier` 1 to 4; every URL at most 2000 characters and `http:` or `https:`; `created_at` must parse and be no more than 24 hours in the future; text fields non-empty after trimming and within the ingest limits; unknown keys are rejected.

Responses: `200 {"accepted": [...], "duplicates": [...]}`; `400 {"error": "invalid", "path": "stories.0.texts.tr.title"}` and nothing is stored (all or nothing); `401` for a missing or wrong token; `413` over the size limit; `415` when the content type is not JSON. Sending the same `uid` again is a duplicate, not an error.

## Run it locally

You need Node 22 and no Cloudflare account. Nothing here calls a paid API.

```bash
cd admin
cp .dev.vars.example .dev.vars    # PowerShell: Copy-Item .dev.vars.example .dev.vars
npm ci
npm run db:migrate:local
npm run dev                       # leave it running; serves http://localhost:8787
```

In a second terminal:

```bash
cd admin
npm run seed                      # posts three invented demo stories
```

Open <http://localhost:8787/admin>. The demo data is two stories in the review queue and one published story. One review story is 2 hours old. The other is about 68 hours old when seeded, so the queue shows a remaining time such as `Kalan süre: 4 sa` (4 hours left) on it in a warning colour; it also has a risk flag and a Turkish title of 100 characters, which is over the publish limit of 90, so it must be shortened to 90 characters or fewer before `Kaydet ve onayla` accepts it (the screen then says the Turkish title is too long and the story stays in review). Running `npm run seed` again does nothing: the stories are duplicates. The seed script reads the token from `.dev.vars`, never prints it, and refuses any address that is not `localhost`, `127.0.0.1` or `[::1]`. The 68-hour story expires about 4 hours after you seed, because expiry runs whenever the queue is opened. To get the demo data back, delete `admin/.wrangler/`, then run `npm run db:migrate:local` and `npm run seed` again.

The example file sets `INGEST_TOKEN=change-me` and `DEV_NO_AUTH=1`; change the token if you like.

To push real stories from the agent into this local screen, run this in `agent/` with the same token value as in `.dev.vars` (the token is read only from the environment):

```bash
export RADAR_INGEST_TOKEN=...             # the INGEST_TOKEN value from admin/.dev.vars
export RADAR_ADMIN_URL=http://localhost:8787
uv run radar push
```

PowerShell:

```powershell
$env:RADAR_INGEST_TOKEN = "..."           # the INGEST_TOKEN value from admin/.dev.vars
$env:RADAR_ADMIN_URL = "http://localhost:8787"
uv run radar push
```

`radar push` only sends stories that exist in the local agent database. Normally that means `radar run` (which calls the paid Anthropic API) has written some; with none, it prints zeros.

`radar push` sends every story it has not pushed yet and prints `{"pushed": N, "duplicates": N, "batches": N, "rejected": [...], "parked": N}`. Running it again right away pushes nothing. It sends the token only to `https://` addresses, or to `http://` on `localhost`, `127.0.0.1` or `[::1]`, and it does not follow redirects.

### When a push is refused

Before sending, `radar push` trims what it safely can to the ingest limits: at most 20 reasons of 300 characters; at most 30 `who`, `numbers` and `versions` entries of 200 characters; `what` to 1000 characters; at most 30 sources; and a `try_url` that is not an `http://` or `https://` link of at most 2000 characters is sent as no link. The texts and the source links are sent as stored.

If the Worker still refuses a story (for example an empty or over-long text, or a source link it cannot parse), that story is skipped and the rest of its batch is sent again, so other stories are not held up. The skipped story's uid is listed under `rejected`, one line per skipped story on stderr names the field the Worker objected to, and the command exits 1. The story is then parked in the local database with the field the Worker objected to, and later pushes leave it out, so they do not exit 1 because of it; `parked` in the printed statistics counts the stories waiting this way. `radar push --list-refused` shows them (uid, time of the refusal, field and Turkish title) without contacting the service and without needing the address or the token. `radar push --retry-refused` sends the parked stories again, for example after the limits on the service changed; a story that is accepted, or already known to the service, is no longer parked, and one that is refused again stays parked with the new field.

To see an approved story on the site, build the site against this server; see [site.md](site.md#against-a-local-admin-service).

Checks: `npm run typecheck` and `npm test` in `admin/`.

After pulling a change that adds a file under `admin/migrations/` (for example `0002_restored_event.sql`, which lets the history record a restore), run `npm run db:migrate:local` again; it applies only the new files and keeps your data. Migrate first, then start the new code. Every decision and its history row are written in one transaction. What runs after a stored approval or rejection (finding the next story, the deploy hook) cannot undo it: if that step fails, the reviewer is sent to the queue with the usual notice, not to the error page. If the database cannot record the history row, the decision is not made either. So until 0002 is applied, "Geri al" changes nothing: the story stays rejected, no history row is written, and the screen shows an error page ("Sunucuda bir hata oldu; istek tamamlanmadı.") instead of the story.

## Deploy

The project's own Worker was deployed with these steps on 2026-11-20 and 21 (steps 1 to 6 and 8). The run page's GitHub token (below) has not been set on the live Worker yet, so starting a run from the admin has never been done for real.

1. Create the D1 database: `npx wrangler d1 create radar`. Put the id it prints in `database_id` in `admin/wrangler.jsonc` (the file holds the project owner's id; a fork needs its own). The id is not a secret. `preview_database_id` in the same file is the id local development uses, so `npm run dev` keeps its own local database whatever the production id is.
2. Create the tables: `npx wrangler d1 migrations apply radar --remote`.
3. Set the ingest secret: `npx wrangler secret put INGEST_TOKEN`. Use a long random value, and use the same one as `RADAR_INGEST_TOKEN` for `radar push`.
4. In Cloudflare Zero Trust, create an Access application that covers `/admin*` on the Worker's hostname and allow only the people who may review. The application must cover only `/admin`: `/api/*` and `/healthz` stay open. Then put the team domain (for example `myteam.cloudflareaccess.com`) and the application's audience tag into the `deploy` script in `admin/package.json` (the file holds the project owner's values; a fork needs its own). Neither is a secret:

   ```
   wrangler deploy --var ACCESS_TEAM_DOMAIN:myteam.cloudflareaccess.com --var ACCESS_AUD:<the application's audience tag>
   ```

   They are passed at deploy time and not kept in `wrangler.jsonc`, because local development and the tests read that file and would then ask for a sign-in that does not exist on your machine. Both must be set. With only one of them set, or neither, sign-in answers 503 and nothing gets in; a plain `npx wrangler deploy` therefore closes the admin screen until the next `npm run deploy`. Optionally add `ADMIN_EMAILS` the same way. Do not set `DEV_NO_AUTH`. Variables set in the Cloudflare dashboard are overwritten by a deploy unless `--keep-vars` is used.
5. Deploy: `npm run deploy`. The hourly expiry cron (`17 * * * *`) in `wrangler.jsonc` is registered by the deploy.
6. Check that `/healthz` answers `ok`, that `/admin` asks you to sign in, and that `/api/stories` answers without signing in.
7. Later updates are deployed by GitHub (see [Automatic deploy](#automatic-deploy)). By hand: apply new migrations first, then deploy: `npx wrangler d1 migrations apply radar --remote`, then `npm run deploy`. New code can rely on a migration (for example `0002_restored_event.sql` for "Geri al", `0004_run_dispatches.sql` for the run page); against a database without it, that action is refused with an error page and nothing changes. The migrations so far only add or widen (a new action, an index, a table), so the old code keeps working on the migrated database in the minutes between the two steps.
8. Optional: set `GITHUB_DISPATCH_TOKEN` to start the daily run from the admin's run page; see [Setting it up](#setting-it-up).
9. Optional: set `SITE_DEPLOY_HOOK` so the site is rebuilt when the published set changes: `npx wrangler secret put SITE_DEPLOY_HOOK`, with an `https://` deploy-hook URL from the site's host. The Worker posts to it (empty `POST`) after a story is approved, unpublished, edited while published, or ingested as already published. A value that is not `https://` is ignored, the URL is never logged, and a failed call is ignored. This has never been run against a real hook; see [site.md](site.md#deploy).

### Automatic deploy

`.github/workflows/deploy-admin.yml` deploys the Worker when a commit that changes `admin/` (or the workflow itself) lands on `main`, and when started by hand from the Actions tab. It runs the type check and the tests, then `npx wrangler d1 migrations apply radar --remote`, then `npm run deploy`; a failed step stops the ones after it, so a failing test never reaches the live Worker. Deploys never overlap, and a running one is not cut off. The Worker's secrets (`INGEST_TOKEN`, `RESEND_API_KEY`, `ADMIN_MAIL_TO` and the others) stay in Cloudflare: a deploy keeps them, so a new secret is still set once with `npx wrangler secret put`.

It needs two repository secrets (Settings → Secrets and variables → Actions), set once:

- `CLOUDFLARE_API_TOKEN`: a token made in the Cloudflare dashboard (My Profile → API Tokens → Create Token → the "Edit Cloudflare Workers" template), with one permission added: Account → D1 → Edit. Limit it to the project's account.
- `CLOUDFLARE_ACCOUNT_ID`: the account id shown on the Workers & Pages overview (32 hexadecimal characters; not the zone id). Not a secret, but kept beside the token. A wrong id, or a token without D1 access to that account, makes the migration step fail with `code: 7403`.

Without them the job stops at its first step with a message saying so. The job runs in the GitHub environment `production`, which GitHub creates on the first run; the secrets can also be moved there and the environment limited to `main`. It first deployed the project's Worker on 2026-12-02.
