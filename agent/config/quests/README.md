# Example quests

Twenty YAML templates copied from the `aa` package: one **format** example and one flow example
per site. None of them carry an identity, wallet, email or handle — every personal value is a
placeholder (`{{wallet}}`, `{{email}}`, `{{url}}`) filled in at run time.

All of them passed `aa quest validate` (schema + policy) when the package was assembled. What
that does not guarantee: **the site changes**. Before using one:

```bash
aa quest import config/quests/dow-points.yaml
aa quest probe https://app.dowprotocol.com/points --identity <id>   # read the page first
aa quest validate dow-points
aa quest run dow-points --identity <id> --dry
```

Most stop at a `manual` step on purpose (answer the quiz, sign, deposit amount, X post URL).
That is the honest boundary between automation and an operator decision. When the page elements
move, fix the selector — or rebuild it with `aa quest new <id> <url> --gen`.

| file | flow | stops at |
|---|---|---|
| dow-points | connect + quiz | quiz answer |
| ammora-checkin | connect + daily | X verification / check-in |
| vapi-earn | earn wall | sign-in |
| qyro-manifest | connect + manifest | manifest tasks |
| syqora-register | form + create | email confirmation |
| bullshot-gem | connect + mining | start mining |
| dogeos-heist | tutorial | heist tasks |
| kiedex-login | form + sign-in | Turnstile / code |
| nilly-faucet | connect + faucet | faucet tab |
| stabilizer-faucet | faucet | claim + swap |
| flint-perps | connect + perps | open/close position |
| whisk-swap | connect + amount | swap confirmation |
| polyester-trade | connect + trade | place trade |
| tzer0-mission | heavy page | run the mission |
| folester-play | connect + play | play one round |
| oripa-raffle | email entry | submit |
| codekitty-whitelist | terminal boot | intro + mint |
| zkunnamed-apply | apply form | fill + submit |
| galxe-daily | galxe quest | verification |
| discord-role | discord role | login + manual grind |
