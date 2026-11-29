# stoeck-lists

Backend for a private Alexa custom skill that adds items to, checks items off and reads the family's EteSync task
lists (the ones Tasks.org shows). One skill (Skill ID `amzn1.ask.skill.76f76fa5-ce12-4b21-982a-cf5319d681a1`), three
locales: English (UK) as the primary one, English (US) synced from it, and Dutch (NL) for Echos set to Dutch (or to a
multilingual mode with Dutch):

    Alexa, ask family lists to add hagelslag to Lidl        -> "Added Hagelslag to Boodschappen Lidl."
    Alexa, ask family lists to check off melk on Appie      -> "Checked off Melk on Boodschappen Albert Heijn."
    Alexa, ask family lists what is on Lidl                 -> "Boodschappen Lidl has 3 items: Melk, Kaas and Brood."

    Alexa, vraag onze lijsten om hagelslag op Lidl te zetten -> "Hagelslag staat op Boodschappen Lidl."
    Alexa, vraag onze lijsten om melk af te vinken op Appie  -> "Melk is afgevinkt op Boodschappen Albert Heijn."
    Alexa, vraag onze lijsten wat er op Lidl staat           -> "Op Boodschappen Lidl staan 3 dingen: Melk, ..."

The answer's language follows the request's locale (nl-* Dutch, everything else English); lists, items and the
backend are the same. On an English Echo the English speech recognizer mangles the Dutch items ("hagelslag" comes
back as "hug a slack"); the backend turns that back into the Dutch item the family uses, then adds it to (or
completes it in) the right EteSync list. On a Dutch Echo the transcription is Dutch already, and the matching only
has to bridge singular/plural, diminutives, spelling variants and typos.

The Dutch invocation name is **"onze lijsten"**, not "gezinslijsten": Alexa allows one-word invocation names only for
a brand the developer owns (compound words are an exception for German skills only), and a two-word name must not
start with an article or preposition (`model.INVOCATION_NL`; `model.check()` tests these rules).

Python 3.11+, the standard library HTTP server, two dependencies (etebase for EteSync, cryptography for the Amazon
certificate chain), pinned with hashes in `requirements.txt`. MIT licence.

## How an item is found

1. **Alexa entity resolution.** The interaction model has a slot type `LIST_ITEM` with the vocabulary: every unique
   task title of all lists the house account sees (open and completed, most frequent first, at most 9,000 values;
   Alexa allows 50,000 per catalog). When Alexa reports `ER_SUCCESS_MATCH`, its canonical value (the Dutch title) is
   used as is. English words for common groceries ("cheese" for Kaas; not in the nl-NL model) and the spoken
   forms in `item_synonyms` (config) are synonyms in the model.
2. **Own matching** of the raw transcription when Alexa found nothing (`stoeck_lists/matching.py`,
   `stoeck_lists/phonetic.py`):
   - normalized text (lower case, no accents or punctuation, also without spaces: "pinda kaas" = Pindakaas),
     filler words in front removed ("some", "a bag of"),
   - the configured `item_synonyms` and a small English-Dutch grocery word list (only items in the vocabulary),
   - a sound key: the transcription read with English spelling rules and the item read with Dutch spelling rules,
     both into the same small set of sounds (Dutch g/ch -> guttural "gh", oe -> "oo", ij/ei -> "ay", ui, eu, sch,
     -tje, -je, final d -> t; English oo, ee/ea, ay/ai, au/aw, ow/ou, silent e, magic e, "u" in "hug" ...), compared
     with an edit distance that knows which sounds an English ear confuses (g/x/h/k, t/d, f/v/w, s/z, the vowels; a
     lost schwa or h is cheap),
   - the best of these scores counts, plus a small bonus for frequent items and for items that were on that list
     before.
   The best candidate is taken when it scores >= 0.78 and is 0.05 ahead of the next item (or >= 0.70 and 0.12
   ahead). Otherwise the transcription itself is added with " (?)" behind it ("Sellotape (?)"), Alexa says so, and
   the family can fix it in Tasks.org. Such titles never enter the vocabulary.
   For **nl-NL** requests the English parts are off (no English sound key, no English word list): normalized text,
   the configured `item_synonyms`, Dutch filler words in front ("een pak", "nog wat", "de"), the Dutch sound key
   of both sides, and Dutch word forms: the same singular ("banaan" = Bananen, "tomaat" = Tomaten, "kroket" =
   Kroketten, "broodje" = Broodjes, "mango's" = Mango) scores 0.95, the same word without the diminutive ("worstje"
   = Worst) 0.85; thresholds as above.
3. **Checking off** only looks at the **open** tasks of that list (Alexa's value first, then the same matching
   against those titles). "I bought pindakaas" without a list name checks it off when exactly one list has it open
   under exactly that name; otherwise the skill asks "Which list?".
4. **No duplicates:** adding an item that is already open on the list adds nothing: "Melk is already on Boodschappen
   Lidl." A completed one is added again as a new task.

On the 84 realistic mangled transcriptions in `tests/grocery_data.py` (and a vocabulary of 176 Dutch groceries) the
matcher finds 80 (95%), leaves 4 unsure and picks no wrong item; 6 of 6 items not in the vocabulary stay unmatched
(`python -m unittest -v tests.test_matching` prints the numbers). On 96 Dutch transcriptions with singular/plural,
diminutives, split compounds, spelling variants and typos (`tests/grocery_data_nl.py`, same vocabulary) the Dutch
mode finds 96 and picks no wrong item; 8 of 8 items not in the vocabulary stay unmatched. Try your own:

    stoeck-lists test-utterance "hug a slack" lidl                    # vocabulary only, offline
    stoeck-lists test-utterance "pinda casa" appie --live             # also the open tasks of that list (read-only)
    stoeck-lists test-utterance "een pak pindakas" appie --locale nl-NL

Every action goes to `data/actions.jsonl` (time, intent, list, raw transcription, chosen item, score, method,
result, a short hash of the Amazon user id; no secrets). Unsure items and low scores there are the place to find new
`item_synonyms`.

## Lists

`refresh-lists` reads the lists (collections) the house account can see and writes `data/lists.json`:
the EteSync uid, the name, and spoken synonyms, generated from the name, in English and Dutch (Lidl; Appie / Albert
Heijn / AH; markt / market; overig / other / rest; menu; toedoe samen / to do together; 3D print / drie d print /
three d print; inpaklijst DJ / packing list DJ; David inpak / David packing; vertrek checklist / departure
checklist; NS vertraging / NS delays; plus the name itself and the name without "Boodschappen"). Both languages'
models get all of them. Edit the synonyms
by hand as you like: `refresh-lists` keeps them for lists it already knows, adds new lists, and drops lists that are
gone. A spoken name can lead to one list only. Read-only lists are listed but not used. The same lists become the
`LIST_NAME` slot type in the model, with the EteSync uid as value id. If the list name is missing the skill asks
"Which list?" and keeps the item in the session.

`serve` refreshes lists and vocabulary at start and every 6 hours, and reloads `lists.json` / `vocabulary.json` when
they change on disk. After new lists or many new items run `make-model` and paste the model again (Alexa only knows
the values of the last model build; the own matching always uses the current vocabulary).

## Tasks written to EteSync

- New tasks: `PRODID:-//stoeck-lists//0.1.0 (reminders as VALARM like tasks.org)//EN` (unfolded; Tasks.org reads the
  PRODID from the first raw line and only skips adding its default reminders when it contains "tasks.org"),
  `DTSTAMP`, `UID`, `CREATED`, `LAST-MODIFIED`, `SUMMARY`, `STATUS:NEEDS-ACTION`, and on a list that is sorted by
  hand (`X-APPLE-SORT-ORDER` on open tasks) the next sort order, so the item ends up at the bottom. Item metadata
  `{"name": UID, "mtime": ...}` as Tasks.org writes it.
- Completing: the stored text of the task is edited, never rebuilt. Only the lines `STATUS` (-> COMPLETED),
  `COMPLETED`, `PERCENT-COMPLETE` (-> 100), `LAST-MODIFIED` and `DTSTAMP` of its VTODO are replaced or added; every
  other line (unknown properties, X- lines, alarms, even the folding) stays byte for byte. Repeating tasks are not
  completed ("... repeats. Please check it off in the app."), as Tasks.org would create the next occurrence.
- Each written item is read back from its encrypted revision before upload and refolded if needed: the stock
  etebase library can store unreadable items (repeated chunks; see mstodo2etesync, "The etebase chunk bug"). Only
  changes since the last listing are fetched (stoken). When Tasks.org changed a task meanwhile, the conflict is
  retried on the new version. An expired session logs in again once.

## Security

The endpoint is public (https://home.stoeckel.nu/alexa/ behind Caddy), so every request is checked as Amazon
requires for skills hosted outside Lambda (`stoeck_lists/verify.py`), and rejected with a bare 400 otherwise:

- `SignatureCertChainUrl`: https, host s3.amazonaws.com (any case), port 443 if given, normalized path starting
  with `/echo.api/` (case-sensitive), no user info.
- The chain is downloaded once (5 s timeout, 64 KiB at most), cached in memory and in `data/certs/`, and checked on
  every request: the signing certificate is valid now, its subject alternative names contain
  `echo-api.amazon.com`, and it chains to a trusted root (system roots, or `ca_file`) via the intermediates
  (cryptography's RFC 5280 verifier, also checking the name).
- `Signature-256`: RSA PKCS#1 v1.5 SHA-256 over the raw body.
- `request.timestamp` within 150 seconds; the application id (context and session) equals `skill_id`.
- Optional `allowed_users` (Amazon user ids); empty = anyone who can use the skill (it stays in development
  status, so only the owner's household can enable it).
- Bodies above 64 KiB are refused (413), chunked bodies too (411); 15 s socket timeout; one request at a time.
- The house account password comes from `STOECK_LISTS_PASSWORD` or `password_file` (refused unless mode 600 and
  owned by the service user) and is never logged. Logs carry no headers, bodies or user ids.
- Docker: non-root (uid 10001), read-only root file system, only `/data` writable, all capabilities dropped,
  published on 127.0.0.1:8791 only.

## Install and run

    python3 -m venv .venv
    .venv/bin/pip install --require-hashes -r requirements.txt
    .venv/bin/pip install --no-deps -e .
    mkdir -m 700 data && cp config.example.json data/config.json     # edit it
    install -m 600 /dev/null data/etesync.password                  # then put the password in it
    .venv/bin/stoeck-lists --data data refresh-lists
    .venv/bin/stoeck-lists --data data make-model                   # data/model/en-GB.json, en-US.json, nl-NL.json
    .venv/bin/stoeck-lists --data data serve                        # 127.0.0.1:8791

`config.json`: `server`, `username`, `password_file`, `skill_id` (the skill's ID from the developer console,
`amzn1.ask.skill.76f76fa5-ce12-4b21-982a-cf5319d681a1`, as in `config.example.json`; one ID for all locales),
`allowed_users`, `listen`, `ca_file` (empty: system roots), `item_synonyms` ({"spoken": "Item"}), `max_vocabulary`,
`read_max` (ReadList says at most this many items, the card in the Alexa app shows all).

### Docker

    cp compose.example.yaml compose.yaml
    mkdir -m 700 data && cp config.example.json data/config.json && install -m 600 /dev/null data/etesync.password
    # put the password in data/etesync.password, then:
    sudo chown -R 10001:10001 data
    docker compose up -d --build
    docker compose run --rm stoeck-lists make-model      # model files in data/model/

Caddy (see `Caddyfile.example`):

    handle /alexa/* {
        request_body { max_size 64KB }
        reverse_proxy 127.0.0.1:8791
    }

The service accepts `/`, `/alexa` and `/alexa/`, so stripping the prefix or not both work. `GET /healthz` says ok.

## Alexa developer console (once)

1. https://developer.amazon.com/alexa/console/ask -> **Create Skill** (already done: Skill ID
   `amzn1.ask.skill.76f76fa5-ce12-4b21-982a-cf5319d681a1`). Name "Family lists", primary locale **English (UK)**;
   type **Custom**; hosting **Provision your own**; template **Start from Scratch**.
2. **Build -> Interaction Model -> JSON Editor** (language English (UK)): paste `data/model/en-GB.json`, **Save**,
   **Build skill**.
3. **Language settings** (the language drop-down at the top -> Language settings): **Sync Locales** with source
   English (UK) and target **English (US)**, so the US locale gets the same model (`en-US.json` is the same file,
   for pasting by hand if you prefer). Then **Add new language -> Dutch (NL)**, Save; in the drop-down choose
   **Dutch (NL)** (it is not part of the sync), JSON Editor: paste `data/model/nl-NL.json`, **Save**,
   **Build skill**. Skill name for Dutch (Distribution -> Skill preview): "Onze lijsten".
4. **Build -> Endpoint**: **HTTPS**, Default Region `https://home.stoeckel.nu/alexa/` (the same for every region
   and locale; leave the other regions empty or set them to the same URL), SSL certificate type:
   **"My development endpoint has a certificate from a trusted certificate authority"** (Caddy's Let's Encrypt
   certificate is one; not the wildcard option, not self-signed). Save. The endpoint applies to all locales.
5. Put the **Skill ID** in `skill_id` in `data/config.json` and restart the service. All locales send the same
   application id, and every request is verified the same way.
6. **Test** tab: set "Skill testing is enabled in" to **Development**. Try "ask family lists what is on Lidl" with
   English (UK) and "vraag onze lijsten wat er op Lidl staat" with Dutch (NL) selected.
   The skill is now usable on every Echo of the Amazon account (and its household profiles) without publishing.
   Account linking is not needed; leave it off. Leave the skill in development: do not submit it for certification.
7. Later, after `make-model`: paste en-GB.json (then Sync Locales again) and nl-NL.json again and Build each.

## Commands

| command | what |
|---|---|
| `serve [--listen HOST:PORT] [--no-refresh]` | the endpoint |
| `refresh-lists` | lists.json (synonyms kept) and vocabulary.json from the live data |
| `make-model [--offline] [--out DIR]` | refresh, then the interaction models for en-GB, en-US and nl-NL (warns, exit 1, if one breaks Alexa's model rules) |
| `test-utterance "<raw text>" <list> [--live] [--locale L]` | what a transcription would match, top 5 candidates (`--locale nl-NL`: Dutch matching) |

`--data DIR` (or `STOECK_LISTS_DATA`) selects the data directory, default `./data`.

## Tests

    .venv/bin/python -m unittest discover -s tests -t .

Signature verification with a generated test CA (valid, tampered body, other key, expired, not yet valid, wrong
host in the SAN, no SAN, untrusted root, missing intermediate, old and future timestamp, wrong application id, bad
certificate URLs incl. Amazon's examples, caching; and Amazon's real, now expired, chain as it was when valid),
intent handling against an in-memory store (dialogs, duplicates, unsure items, check-off only of open tasks,
unknown properties kept, conflicts, expired sessions, allow-list), the same in Dutch for nl-NL requests
(`tests/test_skill_nl.py`), matching quality in English and Dutch, the HTTP server, the models of all three locales
against Alexa's rules (invocation name, unique samples over all intents, slots, values) and the CLI.

Against a local etebase test server (never a real one; the tests refuse other hosts):

    STOECK_LISTS_TEST_SERVER=http://127.0.0.1:3735 STOECK_LISTS_TEST_USER=test1 \
    STOECK_LISTS_TEST_PASSWORD_FILE=~/pw .venv/bin/python -m unittest tests.test_live
    .venv/bin/python tools/e2e_serve.py http://127.0.0.1:3735 test1 ~/pw    # `serve` as a process, signed requests

`tools/jvm/StoeckListsCheck.kt` reads the written VTODOs with Tasks.org's own parser (see the comment in it).

## Limitations

- The Dutch matching was written and tested on transcriptions I wrote myself; how the nl-NL recognizer really
  spells the family's items is untested (the action log shows it).
- Lists and items are shared by the languages; the Dutch model also contains the English spoken list names (and the
  English model the Dutch ones). Harmless, but `item_synonyms` written for the English recognizer also go into the
  Dutch model.
- Alexa's English recognizer decides what text arrives; some Dutch words come back as English words that match
  nothing (or two items equally: "catch up" is Ketchup or Ketjap). Those are added with " (?)". Adding the spoken
  form to `item_synonyms` (and running `make-model`) fixes it for good.
- Alexa entity resolution only knows the values of the last model build.
- One item per request ("add melk and kaas" becomes one item "Melk and kaas (?)").
- Repeating tasks are not completed by voice. Subtasks are treated like any other task.
- The stock etebase library prints a Rust panic to stderr for items it cannot read (the chunk bug); such items are
  skipped, not changed.
