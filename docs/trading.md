# Trade with a friend

[Back to PokeTokenBar Multiplayer](../README.md) · [Instrucciones en español](inicio.md#intercambiar-con-otro-entrenador)

Alex wants an Eevee. Mira wants a Pikachu. Here’s their entire Internet trade, from the first click to the two saved receipts.

| Trainer | Gives | Receives |
| --- | --- | --- |
| **Alex** | Pikachu, 1 Rare Candy and 250 game tokens | Eevee and 1 Mint |
| **Mira** | Eevee and 1 Mint | Pikachu, 1 Rare Candy and 250 game tokens |

**Already have a code?** [Skip to joining](#2-join-with-the-code). Only one of you needs to create an invitation.

## 1. Create an invitation

Alex opens **Trade**, leaves **Internet** selected under **No code yet?** and clicks **Generate code**. If you both want to stay on the same local network, choose **Local only** first.

<p align="center">
  <img src="screenshots/trade-demo/01-start.png" width="660" alt="Alex opens Trade. Generate code is next to the Internet option below the empty invitation field.">
</p>

The app checks that the session is reachable. The first connection can take a little longer while the app sets up the temporary tunnel. Leave the window open.

<details>
<summary>What does it look like while the connection starts?</summary>

<p align="center">
  <img src="screenshots/trade-demo/02-preparing.png" width="660" alt="Generating code with a progress bar while the app starts a temporary Cloudflare tunnel">
</p>

</details>

## 2. Join with the code

Alex clicks **Copy code** and sends it privately to Mira. The button copies the **entire** invitation, even though Alex sees a shortened preview. It starts with `PTB1-`, expires in ten minutes and works once.

Mira opens **Trade** and clicks **Paste** under **I have a code**, then **Join**. Both trainers can now see each other’s collections, items and game balances.

| Alex · Copy code | Mira · Paste and Join |
| :---: | :---: |
| ![Alex's masked invitation with 9 minutes and 58 seconds left](screenshots/trade-demo/03-share.png) | ![Mira has pasted the invitation and the Join button is active](screenshots/trade-demo/04-join.png) |

## 3. Choose what to give

Alex selects **Pikachu**, sets **Rare Candy** to **1** and enters **250** under **Game tokens**. Mira chooses **Eevee** and adds **1 Mint**. Each trainer sees the other’s selection highlighted in green as it changes.

<p align="center">
  <img src="screenshots/trade-demo/05-offer.png" width="764" alt="Alex selects Pikachu and sees Mira’s Eevee highlighted. The summary includes the Rare Candy, Mint and 250 game tokens.">
</p>

<details>
<summary>See the same offer from Mira’s side</summary>

<p align="center">
  <img src="screenshots/trade-demo/05b-offer.png" width="764" alt="Mira selects Eevee and one Mint. Alex’s Pikachu appears on the right, and Mira’s net change is plus 250 game tokens.">
</p>

</details>

## 4. Review both sides

Each trainer clicks **I’m ready**. Compare **You give** and **You receive** before confirming. Notice how Alex’s outgoing items appear on Mira’s incoming side.

| Alex · −250 game tokens | Mira · +250 game tokens |
| :---: | :---: |
| ![Alex reviews Pikachu, a Rare Candy and 250 tokens for Eevee and a Mint](screenshots/trade-demo/06-review.png) | ![Mira reviews Eevee and a Mint for Pikachu, a Rare Candy and 250 tokens](screenshots/trade-demo/06b-review.png) |

If something looks wrong, choose **Edit offer**. Any change means both trainers must mark themselves ready again.

## 5. Confirm on both sides

Alex clicks **Confirm trade** first. On Mira’s screen, the green **Trade confirmed** message appears under **You receive**. Mira still has 400 tokens. The trade goes through when Mira clicks **Confirm trade** too.

<p align="center">
  <img src="screenshots/trade-demo/07-confirm.png" width="660" alt="Mira sees Alex’s confirmation in green and can still review the offer before giving final approval.">
</p>

## 6. Check the receipts

Look for **Trade committed** and the new entry in **Trade History**. Each trainer can check their new balance in the bottom left. Choose **New trade** for another exchange.

| Alex · 700 game tokens | Mira · 650 game tokens |
| :---: | :---: |
| ![Alex’s saved trade with Mira and final balance of 700](screenshots/trade-demo/08-result.png) | ![Mira’s saved trade with Alex and final balance of 650](screenshots/trade-demo/08b-result.png) |

We checked both saves after the exchange. They recorded the same trade ID and the following changes.

| Save | Pokémon exchanged | Rare Candies | Mints | Game tokens |
| --- | --- | ---: | ---: | ---: |
| **Alex** | Pikachu → Eevee | 5 → 4 | 3 → 4 | 950 → 700 |
| **Mira** | Eevee → Pikachu | 5 → 6 | 3 → 2 | 400 → 650 |

## If you can’t connect

- **Join is unavailable.** Copy the full invitation again using **Copy code**. A `PTBSYNC1` code pairs your own devices. Trades use `PTB1-`.
- **The code expired or the host closed the window.** Create a fresh invitation and keep the host window open.
- **The Internet session won’t start.** Give the connection check time to finish. If Cloudflare is temporarily limiting sessions, try again later. On a shared network you can use **Local only**. See [Internet hosting](README.en.md#internet-hosting) for supported systems.

---

These 11 screenshots come from one live Internet session between two separate demo profiles on the same Mac. Both used the packaged Windows and Linux desktop client with English labels. The invitation has been used and the session is closed. [See the native Mac trade screen](screenshots/trade.png) · [Run the cross-platform tests](README.en.md#verify-the-clients)
