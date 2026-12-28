# alezyn.gg

A Windows desktop companion for League of Legends that helps you choose runes during champion select. The interface is in Portuguese and English.

[Website](https://alezyngg.github.io)

*Português mais abaixo.*

![Champion select](docs/champion-select.png)

## What it does

- **Two rune options per matchup.** During champion select it shows the most used rune page and the one with the highest estimated win rate, always with the number of games behind each. The player chooses.
- **Full rune page.** Runes appear in the same order as in the client, and hovering a rune explains what it does.
- **One click to apply.** It creates a rune page called "Alezyn" and does not touch your other pages. If your pages are full, it asks before replacing one.
- **Items and skill order.** Shows two full builds, the most built and the one that wins most, and the usual skill order.
- **Match screen.** Shows the matchup, a timer, the runes you picked, items and skill order. It does not react to what happens in the game.
- **After the match.** Shows your own numbers (KDA, CS, gold, damage, vision and items) next to your lane opponent, identified only by champion, and the average for that champion. Your history stays on your computer.
- **Usage notice.** The first time it opens, the app shows a usage notice and only works after you accept it.

![Match screen](docs/match-screen.png)

![After the match, with sample numbers](docs/after-match.png)

*After the match, with sample numbers.*

Optional features, all off by default:

- apply the preferred rune option after you lock in;
- use the champion's most common summoner spells instead of the ones you set;
- suggest champions that do well against the likely lane opponent;
- accept the ready check, after a 3-second pause so you can decline.

## Where the data comes from

The app collects recent Ranked Solo/Duo matches from the BR server through the official Riot API. It stores only champion, lane, lane opponent, runes, summoner spells, items, skill order, performance numbers (KDA, CS, gold, damage, vision), patch and result. **No player names or IDs are stored.**

| Source | Used for |
| --- | --- |
| LEAGUE-V4 | Ranked player lists, to find recent matches |
| MATCH-V5 | Match IDs, match details and timeline (skill order) |
| Data Dragon | Names, icons, art and descriptions |
| League Client API (local) | Champion select, rune pages, summoner spells, lobby, ready check, game start and end, end-of-game stats |
| Live Client Data API (local) | Match timer |
| GitHub Releases | App updates and ready-made statistics |

The app does not read or change game memory, and it does not reveal hidden player names.

## Running it

Requires Windows. No API key is included and none is needed to use ready-made statistics once they are published. To collect matches yourself, use your own key from the [Riot Developer Portal](https://developer.riotgames.com/). It stays on your computer.

**From source:** install Python 3.9 or newer, run `pip install pillow`, then open `alezyn_gg_v1.7.pyw`.

**Build the .exe:** double-click `criar_exe_v1.7.bat`. The program is created in the same folder.

## Status

Personal project, under development and awaiting review on the Riot Developer Portal.

---

## Em português

Aplicativo para Windows que ajuda a escolher as runas durante a seleção de campeões do League of Legends.

- Mostra duas opções para o confronto: a runa mais usada e a de maior chance estimada de vitória, com o número de jogos de cada uma. Quem decide é o jogador.
- Um clique cria a página "Alezyn" no LoL, sem mexer nas suas outras páginas.
- Mostra também duas montagens completas de itens e a ordem de habilidades mais comum.
- No fim da partida, mostra seus números ao lado do oponente da lane e da média de quem joga aquele campeão. Seu histórico fica só no seu computador.
- Aplicar a runa sozinho, usar os feitiços mais comuns, sugerir counter e aceitar a partida são opcionais e vêm desligados.
- Na primeira abertura, o app mostra um aviso de uso e só funciona depois do aceite.
- Os dados vêm da API oficial da Riot, sem nome nem identificação de jogadores.

**Para usar:** instale o Python 3.9 ou mais novo, rode `pip install pillow` e abra o `alezyn_gg_v1.7.pyw`. Para gerar o .exe, dê dois cliques em `criar_exe_v1.7.bat`. Nenhuma chave vem junto. Quem quiser coletar partidas usa a própria, que fica só no computador dela.

---

alezyn.gg is not endorsed by Riot Games and does not reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games and all associated properties are trademarks or registered trademarks of Riot Games, Inc.
