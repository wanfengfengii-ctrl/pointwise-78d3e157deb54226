# 跨印批接续校样

印批就是原接口中的稿轮。一次接续涉及同一冻结录稿下两个不同的未封稿轮、前批的一个已有校样和两张不同的原展签。两轮都已排入这两张原签，登记时它们在两轮及该校样固定输入中仍为相同的单行冻结原文。每个稿轮只能参加一张接续单。用原领样号，本台号沿用领样归属。以下示例用前批 `R`、后批 `N`、校样 `P`、接续单 `C`，原签顺位是 `X`、`Y`。

## 登记和领妥

- 正式端 `POST /continuations` 接收 `{"continuation":"C","front":"R","back":"N","proof":"P","entries":["X","Y"]}`。返回以上字段以及 `station`、`policy`。`policy` 在全服务统一为 `formal` 或 `proof`，分别表示正式端裁决或校样台裁决。成功登记可同参复领，返回相同登记件。
- 联网时，校样端 `POST /continuations/C/install` 接收 `{}`，领妥后返回同一登记件。领妥后，签件和成功原件的复领均可在正式端停机时完成。

## 签出及回交

校样端沿用 `POST /operations`，新增 `{"kind":"notice","continuation":"C","proof":"P","op":"A","entry":"X","text":"陶罐"}`。`text: null` 表示明确跳过，仍占该条顺位。替文是非空单行，且与登记时的原文码点数相等。LF 或 CR 会另起一行，不能用作单行替文。原签顺位从 1 起。第二条须在第一条于校样台签妥后才可首次签出。由本台给出实际顺位；同条另号重签或越序返回 409。

返回的通知件沿原 `GET /operations/{op}` 复领。通知件的外部字段如下。

```json
{"version":1,"kind":"notice","round":"R","proof":"P","station":"desk","op":"A","data":{"continuation":"C","ordinal":1,"entry":"X","text":"陶罐"}}
```

正式端仍用 `POST /intake` 收原样通知件，沿用 `GET /receipts/{op}` 查该件。已收但尚不能核定归批的回执为 `pending`。补齐材料后可按原件续办。已结回执为 `accepted`，列 `continuation`、`ordinal`、`entry`、`op`、`batch` 和 `text`。`batch` 是实际归入的稿轮；通知件的 `round` 始终是原领样的前批号。跳过也有归批原执，其 `text` 为 `null`。实收和校样签件沿用各自原操作号的唯一性范围。

后件可先记收，但只有前件已核齐才可依次核定归批。无截点时归批待核。截点为 0、1 或 2，表示前批所含的连续条数，核定后保持不变。

## 截批及查单

- 正式端 `POST /continuations/C/cut` 接收 `{"request":"divide"}`。`formal` 口径下，首次办妥时以正式端已核齐的连续通知为准，只见第二条时截点为 0。
- `proof` 口径下，校样端在同一路径收 `{"request":"divide"}`，按本台截至该次首次办妥时已签出的连续通知出截据，返回 `continuation`、`proof`、`station`、`request`、`cutoff`。正式端同路径可收带 `evidence` 的请求，`evidence` 是校样台原样截据。正式端在欠台据时返回 `pending`，同号补得台据可续办。校样台可在截批后继续依登记出余件。
- 正式端办成截批返回 `status: "cut"` 和 `cutoff`。同号同参可复领同一结果，另号再截或与已办原据不符返回 409。
- 正式端 `GET /continuations/C` 只读。返回 `grant` 登记件、`cutoff`、`missing`、`receipts`。尚未核定的截点为 `null`。`missing.cut` 表示是否尚欠截点，`missing.items` 按升序列尚欠原通知件的顺位，已收待核的原件不列为欠件。`receipts` 按顺位列已完成的归批原执。

## 交印及原办理

两批沿原 `POST /seals` 交印。前批须有核定截点并核齐该前缀。其余通知只关系后批。后批须等前批封成且两条均核定。待结沿原 `pending` 回执，无册号，可按原封册号续办。原 `GET /editions/{edition}` 返回固定印本。参与接续的印本在 `preview.continuation` 列 `id` 和 `notices`。`notices` 按顺位列本批实际采用的替文，每项含 `ordinal`、`entry`、`op`、`text`、原展签 `revision` 和 `source`。跳过与归入另一批的通知不列入本批 `notices`。替文落在实际归入稿轮的原签正文中，原排版方式照常。

登记后，正式端拒办两个受控稿轮中这两张原签的普通改字首办，仍允许已成功的普通请求按原参复领。其他展签、普通稿轮和既有印本沿原接口。改参、串单或失格返回 409，未知引用返回 404。JSON、字段及值错误沿原接口的 400 或 422。待收及待结回执沿原 HTTP 200 约定。与原录稿和校样接口一样，回交方是馆务进程，传递原服务返回的通知件或截据。

## 办理示例

沿用 `samples/handout.json`，两个稿轮的 `X` 和 `Y` 原来都印「陶瓶」。校样台签 `A` 把 `X` 改为「陶罐」，再签 `B` 把 `Y` 改为「瓷瓶」。只回交 `B` 时要求截批。选正式端口径，前批可以原文交印，补交 `A` 后两条归后批。选校样台口径，台上已签两条再截，前批在欠原据时待结，核齐后两条归前批。两种口径下，原签 `X` 和 `Y` 的藏品出处都各自保留。若两端在 `A` 已签且已回交、`B` 尚未签出时办妥截批，前批只采用 `A`，后批只采用 `B`。

## 运行

`.pointwise-runtime.json` 的 `start` 启动正式服务，`/health` 用于检查服务就绪。启动参数可注入回环地址和端口。校样服务仍用 README 的第二条启动命令。原 `verify` 和 `demo` 分别运行原回归和剪贴校字演示。`python3 -B continuation_demo.py v1` 观察现有接口在逆序来件下的表现。功能完成后，`python3 -B continuation_demo.py v2` 用独立演练库调用两端，按服务公布的口径核对实际交印链路。
