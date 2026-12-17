# 和田研フォント再構築の技術調査と設計案

2026年12月17日

配置補正を持たない設計を、実際の輪郭・骨格で評価した結果は [Takao との比較実験](TAKAO_STUDY.md) にまとめた。

**原本の筆画情報を引き継ぎ、字形の組合せは部品の参照と構造上の関係だけで記述する。** 幅の配分、拡縮、移動、字間に相当する部品間の余白は、部品の形状と書体から共通のアルゴリズムで求める。初期実装は Python とし、旧 UtiLisp の出力を比較基準にする。書体やウェイトを変えても、同じ組合せデータから再計算できることを設計の基準とする。

## 1. 引き継ぐ資産と実測

上流の `main` は `41b4b80b31c43342d1c59d3f46a322f8fb31244b` を確認した。旧骨格は左上原点、右・下方向が正の 400 単位四方で、点の配列、型と点番号を持つ筆画要素、接続や線幅などの属性からなる。組合せデータは `yoko`、`tate`、`kamae`、`kamae2`、`tare`、`nyou` などの入れ子に加え、別名、配置制約、`xscale`、明示的なアフィン行列を含む。旧実装の `yoko`・`tate` も単純な等分ではなく、`xunit`・`yunit` と筆画間の制約から配置を計算する。囲み系には内部領域を求める処理がある。[上流のデータ仕様](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/docs/data.html) · [旧組合せ処理](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/lisp/newjoint.l) · [筆画間の制約](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/lisp/limit.l)

現行の `load.l` は `prim-pack.l` の後に組合せやパッチを読み込む。実測で `prim-pack.l` 全体は EUC-JP として厳密にデコードできず、`pack.l` でも文字列をバイト値の列として扱う。正規化の入口ではバイト列を保存し、通常テキストとパック表現を扱い分ける。`prim-all.l` は人が確認できる対応資料として使い、実際の有効定義はロード順と UtiLisp の展開結果で確認する。たとえば `joint-patch.l` は `defjoint` を書体属性の登録から `setq` に再定義する。実行時にも「右」「父」「基」の補正が既定値に入ることを確認した。[ロード順](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/lisp/all.l) · [パック形式の実装](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/lisp/pack.l) · [旧補正データ](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/jointdata/joint-patch.l)

UtiLisp/C `983c91ce20e997d24e47ead4457edf90f2250a8b` で、亜・明・品・国・広・近・幽・林・森・あ・ア・右・有・父と旧キー `1-64-03` を、`mincho-patch`、`gothic-patch`、`naal-patch` の各設定で実行し、計45件の空でない Type 1 CharString を確認した。さらに明朝で「右・品・有・父」の旧補正済み出力と、旧プログラムに元の構造式を直接渡した出力を比較した。4字とも展開後の骨格点数は同じで、CharString は異なった。「右」「品」は同じ部品構成で配置が変わる例で、「有」では補正済み定義が `たて月` から `月つくり` への部品選択も変えている。CharString の差は処理の差を示す。字形品質の判定には後述の輪郭比較を使う。[再現手順の出典](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/README.md) · [元の構造式](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/jointdata/alljoint.l) · [UtiLisp/C](https://github.com/tanakat01/utilispc/tree/983c91ce20e997d24e47ead4457edf90f2250a8b)

## 2. 最近の研究と既存形式

| 研究・形式 | 今回の設計に使う判断 |
| --- | --- |
| 日本語字形の骨格生成（Liu ほか、ACCV 2024） | 輪郭から骨格を推定する研究。見た目の近い推定でも筆順や筆画方向に差が出た。和田研に残る型・接続・点の順序は移行時に直接拾い、輪郭からの推定は骨格が欠けた資料の補助に使える。 [論文](https://openaccess.thecvf.com/content/ACCV2024/papers/Liu_Fine-tuning_Large_Language_Models_for_Automatic_Font_Skeleton_Generation_Exploration_ACCV_2024_paper.pdf) |
| Stroke2Font（2026） | 筆画要素を階層化し、形状の変形をパラメータ化する中国語フォントの研究。部品と筆画の構造を持ち、書体側で形状を変える設計の先例になる。 [論文](https://www.mdpi.com/1999-4893/19/3/231) |
| VecFontLLM・CompVecFont（2026年のプレプリント） | 前者は粗い配置を予測するアンカーと曲率を担うベジェ制御点を分ける。後者は部品の出現と輪郭を対応づける。配置と曲線の扱いを分ける設計に参考になり、中国語データでの生成結果は和田研の補正削除とは独立に評価する。 [VecFontLLM](https://arxiv.org/abs/2607.17251) · [CompVecFont](https://arxiv.org/abs/2612.14178) |
| KanjiVG と KAGE | KanjiVG は SVG のパス・グループ・拡張属性で筆順や部品を保持する。KAGE は筆画と部品から字形を生成する公開実装で、筆画描画と部品参照を分ける実例になる。 [KanjiVG 形式](https://kanjivg.tagaini.net/svg-format.html) · [KAGE Engine](https://github.com/kurgm/kage-engine) |
| SVG 2、UFO 3、OpenType | SVG は骨格の可視化・交換に向く。UFO の GLIF は開いた輪郭や識別子も保持でき、生成済みの輪郭をフォントエディタに渡しやすい。GLIF と TrueType の部品参照は具体的な変換を表せるため、配置計算後の成果物に使える。 [SVG 2 Paths](https://www.w3.org/TR/SVG2/paths.html) · [UFO 3 GLIF](https://unifiedfontobject.org/versions/ufo3/glyphs/glif/) · [OpenType glyf](https://learn.microsoft.com/en-us/typography/opentype/spec/glyf) |

## 3. スケルトンデータ

制作原本は **部品ごとの UTF-8 JSON と、バージョン付きの JSON Schema** を推奨する。実装に依存しない形式で、筆画や部品単位の変更をレビューできる。1部品の編集に伴う差分はそのファイルに収め、書き出し時はキー順と数値表記を一定にする。スキーマで形を検証し、参照整合性と幾何の妥当性は読み込み時に検証する。[JSON Schema Draft 2020-12](https://json-schema.org/draft/2020-12)

- **一次資料としての骨格。** 部品には安定 ID を与える。旧 `ten`・`tate`・`hira-long` などは筆画型として保持し、安定した点 ID への順序つき参照、`link` に由来する接続関係、点ごとの幅情報がある場合はその値を持たせる。接続と見かけ上の交差を区別する。旧要素の順序は保存し、筆順を確認できた場合だけ筆順として明記する。
- **編集と交換に使う曲線。** 新規に描く中心線は線分と三次ベジェを基本とする。旧筆画型から導出できる中心線は生成物とし、点列をベジェ制御点に読み替えることで意味が変わる場合は、旧筆画型と役割付き点参照を優先する。`outline` 型に由来する閉輪郭は輪郭として取り込む。線幅や始終端の扱いは、旧データに明記された値を保持し、書体共通の肉付けパラメータを別途適用する。
- **座標と帰属。** 初版の部品座標は旧来の右向き X・下向き Y と 400 単位の設計枠を使い、範囲外の有効な点も許容する。フォント出力時に UPM と基準線を使って上向き Y に変換する。部品 ID、字形 ID、Unicode 文字列、旧名・旧 JIS 番号の対応を明示し、未対応の旧キーを保持する。読み込みで見つかった未知の属性、重複定義、曖昧な文字対応は移行記録に残す。

SVG を制作原本とする案でも、拡張属性で上記の情報を格納できる。JSON を選ぶ理由は、筆画型・接続・参照を復元するための SVG 拡張仕様を別途設計するより、必要なフィールドを直接検証できるため。SVG はプレビューと交換、UFO はフォント編集用の出力に使う。[KanjiVG の拡張属性](https://kanjivg.tagaini.net/svg-format.html) · [UFO の拡張データ](https://unifiedfontobject.org/versions/ufo3/glyphs/glif/#lib-custom-data-storage)

## 4. 字形ごとの配置補正を持たない組合せデータ

字形の構造は、再利用する部品の参照を持つ有向非巡回グラフとして格納する。組合せノードは**関係の型と順序つきの子**だけを持つ。同じ部品が複数回登場しても、展開した木の経路で各出現を区別できる。

| 旧演算 | 初版の演算 | 子の順序と関係 |
| --- | --- | --- |
| `yoko` | `left-right` | 左から右。2個以上 |
| `tate` | `top-bottom` | 上から下。2個以上 |
| `kamae` | `enclose` | 囲み、内部。開口は囲みの骨格から求める |
| `tare` | `enclose-upper-left` | 上・左を覆う部品、右下側に入る部品 |
| `nyou` | `enclose-lower-left` | 左・下を覆う部品、右上側に入る部品 |
| `kamae2` | `enclose-two` | 囲み、内側左、内側右 |

以下は `品` の構造を展開した形式例。

```json
{
  "id": "uni54C1",
  "unicode": ["品"],
  "structure": {
    "op": "top-bottom",
    "children": [
      {"ref": "口"},
      {"op": "left-right", "children": [{"ref": "口"}, {"ref": "口"}]}
    ]
  }
}
```

Unicode IDS の `⿱口⿰口口` は人が構造を確認するための併記に使える。JSON の構造を採用する理由は、Unicode を持たない再利用部品にも安定 ID で参照でき、必要な役割と演算の引数を検証できるため。部品を平坦な配列にして位置を持たせる方式では、「品」の下段二部品を一群として配置する意味が失われる。[Unicode の Ideographic Description Sequences](https://unicode.org/versions/Unicode18.0.0/core-spec/chapter-18/) · [旧データの「品」](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/jointdata/alljoint.l#L3583)

組合せスキーマは未知の項目を拒否し、平行移動・拡縮・行列・比率・余白・配置用矩形・字形固有の規則名を持つ項目を定義しない。ルールの入力は演算型、子の役割、骨格と輪郭の幾何、書体の共通設定に限定する。Unicode、字形 ID、部品名で分岐したり、部品の複製に配置補正を埋め込んだりすると、規則の一般化を検証できなくなる。部品の異体は、筆画の形・種類・接続に意図した違いがあり、その違いを部品単体で説明できる場合に扱う。

旧 `joint` の行列と `xscale` などは、由来と旧出力を説明する移行記録に保存する。元の構造式と補正済み定義で部品参照が食い違う場合は、配置ではなく構造選択として判定する。部品の姿勢・接続・点画に本来の差があれば該当する部品を参照し、判定できない場合は未解決として報告する。具体的な変換行列は毎回の計算結果としてプレビューに表示でき、編集用の原本とは独立に再生成できる。

## 5. 組合せアルゴリズム

**初期配置、余白の計算、輪郭での検証**を段階化する。旧処理の筆画間制約と内部領域の考え方を受け継ぎ、字形ごとの数値の代わりに、同じ構造に適用できる量を使う。

1. **部品の特徴を計算する。** 選択した書体の肉付けを見積もり、外接矩形、軸ごとの占有範囲、見かけの中心、画線密度、囲みの開口と内部の空き領域を求める。旧 `xunit`・`yunit`、`kamae` などは特徴の抽出を検証する資料に使う。書体別の横画・縦画の太さや終端飾りを見積もりに含めると、明朝と太いゴシックで必要な余白を同じ規則から求められる。
2. **構造から初期配置を作る。** `left-right` と `top-bottom` は、部品の自然な比率・占有範囲・密度に応じて主軸を配分し、交差軸では見かけの中心をそろえる。`enclose` 系では、囲みの内側や開いた側が作る空き領域を探索する。`enclose-two` は同じ空き領域に2部品を同時に置き、相互の余白も確保する。「品」はまず下段の `口` 同士をそろえ、次に下段全体と上段を調整する。
3. **同じ制約で配置を調整する。** 各子の X・Y 方向の拡縮と移動を変数にする。字面を囲む枠、部品の順序、許容する変形量、意図しない重なりを制約にし、目標余白との差、部品の変形、全体の光学的重心のずれを小さくする。候補の絞り込みには外接矩形、隣接部品の調整には走査線の占有プロファイル、最終確認には肉付け後の輪郭間距離を用いる。接続が明示された筆画は許容する。書体と構造ごとに共通の重み・探索順・同点時の選択順を固定し、解がない場合は違反した制約を出力する。
4. **肉付けして閉輪郭を作る。** 位置を決めた中心線に、書体の線幅、筆画の接合、はね・はらい・うろこを適用する。重なりの整理、輪郭方向と穴の検査、許容誤差を固定した曲線近似を行う。汎用のパス膨張は等幅の基礎部分に使え、明朝の終端や可変幅には筆画型に応じた処理が必要になる。残った部品間の衝突は制約の失敗として扱う。[GPU-friendly Stroke Expansion, HPG 2024](https://linebender.org/gpu-stroke-expansion-paper/) · [Skia PathOps の Python バインディング](https://github.com/fonttools/skia-pathops)

比較実験では、(A) 外接矩形と固定余白、(B) 部品の占有プロファイルと書体ごとの余白、(C) B に輪郭での制約確認を加えたものを同じ標本で比較する。A は実装と診断が容易で、B は「近」のように矩形に大きな余白を含む部品を扱いやすい。C の追加コストに見合う改善は、穴・接触・太いウェイトの失敗件数で評価する。旧補正から規則のパラメータを推定する場合は、同じ部品の系列を学習用と評価用にまたがらせず、未知の組合せへの効果を測る。

同一の構造・骨格・書体設定には、決定的なアルゴリズムは同一の形を与える。旧版にこうした入力が同じでも意図的に異なる配置があれば、旧版の図形を一字ずつ一致させることと、配置補正を持たないことの両立には追加の構造情報が要る。新しい構造型を追加するのは、同じ関係を複数の字形で説明できる場合に限る。

## 6. 使用言語と出力

| 候補 | 適性と採用条件 |
| --- | --- |
| **Python** | 初期実装。バイト列の読込、型付きのデータモデル、検証、旧処理系との比較、フォント出力を一つの CLI で試せる。FontTools と fontmake の既存処理を使い、輪郭の和集合には Skia PathOps を候補とする。 [fontmake](https://github.com/googlefonts/fontmake) · [Skia PathOps](https://github.com/fonttools/skia-pathops) |
| **Rust** | `kurbo` のベジェ・座標変換などがあり、幾何処理の高速化や WASM 共有に向く。Python 版の全字ビルドを測り、輪郭演算や配置探索が支配的ならその部分から移す。 [kurbo](https://docs.rs/kurbo/latest/kurbo/) · [Fontations](https://github.com/googlefonts/fontations) |
| **TypeScript** | ブラウザでの骨格表示や部品編集に向く。KAGE の実例もある。初期段階では JSON と SVG を読み込む表示側の候補とし、同じ配置ロジックがブラウザで必要になった時点で共有方法を決める。 [KAGE Engine](https://github.com/kurgm/kage-engine) |
| **UtiLisp/C** | 旧ロード順と肉付けを含む参照実装。ピン留めした版で基準の骨格・輪郭を生成し、移植版の差を追跡する。 [UtiLisp/C](https://github.com/tanakat01/utilispc) |

最初は編集・検査用に骨格と輪郭の SVG、フォント制作用に UFO、配布試作に静的 OpenType/CFF を出す。TrueType が必要になったら三次ベジェの二次近似に許容誤差を設定する。複数ウェイトはまず個別に検証する。可変フォントを作る段階では、各マスターで輪郭の対応を保てる肉付けと重なり処理を別途検証する。[OpenType CFF](https://learn.microsoft.com/en-us/typography/opentype/spec/cff) · [FontTools cu2qu](https://fonttools.readthedocs.io/en/latest/cu2qu/index.html) · [OpenType Font Variations](https://learn.microsoft.com/en-us/typography/opentype/spec/otvaroverview)

## 7. 移行と採用判定

1. **構造の移行。** 上流コミット固定の原資料から、部品インベントリ、構造式、文字対応、旧補正の一覧を作る。対象ファイルの全定義を変換済み・比較資料・要確認として集計し、未定義参照、循環、旧記号の衝突、部品選択差を明示する。旧ファイルを現代のデータとして評価実行せず、再現用の上流コードと移行用の読み取り処理を分ける。配布に進む前に、継承データ・継承コード・新規実装・生成フォントそれぞれの由来と配布条件を記録する。[上流の配布条件と出典](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/LICENSE.md)
2. **ひと通り生成できる試作。** `明・林・森・品` で配置と入れ子、`国・広・近・幽` で囲み、`右・有・父` で旧補正の影響、`あ・ア` で部品合成を要しない筆画を検証する。各字で解析した部品構成、計算した配置、骨格・輪郭 SVG を確認できるようにし、明朝とゴシックの静的フォントまで通す。
3. **補正なしの品質を判定。** 同じ入力の出力再現性、参照解決、部品数と接続、意図しない輪郭交差、必要な穴、最小余白を自動検査する。旧出力との比較は同一座標系に揃えた輪郭距離と複数サイズでのラスタ差分を出し、目視で部品の詰まり・疎らさ・光学的中心・旧版からの改善を判定する。旧補正への近さは診断値として記録する。採用は、補正データを入力しない状態で既知の難例と未調整の字群の双方を評価し、許容閾値を最初の標本で定めてから判断する。

今回実行したのは旧版の代表字の生成と構造式との比較まで。新方式が補正なしで許容品質を満たすかは、試作と評価で検証する。
