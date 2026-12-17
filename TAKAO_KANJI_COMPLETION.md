# Takao 明朝の漢字組合せデータの補完

Takao 明朝 `003.03.01` の Unicode cmap を基準に、CJK 統合漢字、CJK 互換漢字、「〇」を含む10,138字を調べた。「々」などの繰り返し記号は対象外とした。互換漢字98字と補助面の漢字を符号位置ごとに扱い、同じグリフ ID を割り当てた場合も別々に記録した。他の Unicode cmap との照合でも追加の対象字はなかった。

## 和田研の既存定義

和田研キットの文字名と、`jis3-*.l` に含まれる補助漢字の数値キーを照合した。`1-16-01` は JIS X 0212 の「丂」、`1-64-03` は「踧」に対応する。JIS X 0213 の同じ並びの面区点を適用すると別の字になる。補助漢字の数値キーから見つかった組合せ2,750字を含め、8,743字に既存の組合せがある。これらは部品参照まで確認した。残りは既存の単独骨格407字、定義のない988字だった。[和田研フォントキット](https://github.com/tanakat01/wadalabfont/tree/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit)

## 結果

| 補完前の状態 | 既存組合せを参照 | 新しい組合せ | 単独部品を参照 | 合計 |
| --- | ---: | ---: | ---: | ---: |
| 和田研の組合せあり | 8,743 | 0 | 0 | 8,743 |
| 和田研の単独骨格あり | 0 | 355 | 52 | 407 |
| 和田研に定義なし | 0 | 986 | 2 | 988 |
| 合計 | 8,743 | 1,341 | 54 | 10,138 |

新規部品は238点。単独字のアウトラインから51点、組合せ字の部品領域から187点を作成した。うち81点は複数字で使った。推定した1,341字は、輪郭の裏付けが比較的強い497字、候補が妥当な503字、部品の重なりや候補差を要確認とした341字に分かれた。確信度は分解の推定と輪郭の照合に基づく目安で、`coverage.csv` から字ごとの根拠を確認できる。

10,138字の定義、全ての部品参照、新規骨格238点を検証した。未収録字、未定義参照、未使用の新規部品はいずれも0件。組合せの推定と単独部品の追加を行った1,395字はすべて描画できた。使った旧部品723点のうち721点は和田研明朝の肉付けで描き、2点は旧中心線から描いた。

復元輪郭と Takao の輪郭は、それぞれ外接矩形の長辺と中心を揃えて比較した。共通の初期配置での面積 IoU は中央値0.223、10パーセンタイル0.119。192画素の比較格子で相手の塗り領域から4画素以内を一致とした F1 の中央値は0.643だった。この結果には部品の輪郭差と配置差の両方が含まれる。[字形別の比較値](takao_kanji_completion/render_metrics.csv)

## 推定の方法

- 日本字形を明示した IDS と字形の部品グループを候補にし、Takao の輪郭で主軸方向の空隙、囲みの内外、重なり、部品形状を照合した。互換漢字には独立した符号のまま候補を選んだ。標準の字形変更が確認されている場合も、既存の和田研定義の有無と Takao 側の字形を区別した。[BabelStone IDS](https://www.babelstone.co.uk/CJK/IDS.HTML) · [CJKVI IDS](https://github.com/cjkvi/cjkvi-ids) · [KanjiVG](https://github.com/KanjiVG/kanjivg) · [JIS 例示字体の変更](https://www.asahi-net.or.jp/~ax2s-kmtn/ref/jisrev.html)
- 亻・刂・礻などは構造上の役割に応じて和田研の部品を参照した。和田研にない部品は、Takao の単独字形か、親字から切り出した領域を使って中心線・接続・半径を記録した。複雑なまとまりの内部を安全に切り分けられない場合は、そのまとまりを部品として取り出した。複数字で使える部品には共通の参照を割り当てた。
- 構造式の項目は演算子・子の並び・部品参照。個別字形の移動量や変形行列は含まない。プレビューは共通規則で子の配置を計算する。座標があるのは新規部品の骨格と描画出力で、部品骨格は長辺と原点を共通化している。
- 「乎」は分離している二つの点画を抽出した。「疌」「粛」は筆画が重なる組合せとして扱い、境界の曖昧さを要確認にした。「扌」「𠆢」「辶」「〇」は単独の部首・字形として収録した。

## 成果物

| ファイル | 内容 |
| --- | --- |
| [recipes.json](takao_kanji_completion/recipes.json) | 全10,138字の組合せ・単独部品参照。既存字は和田研キットのシンボルを参照 |
| [takao_components.json](takao_kanji_completion/takao_components.json) | 新規部品の中心線・接続・半径、採取元、利用字数 |
| [coverage.csv](takao_kanji_completion/coverage.csv) | 全字の判定、採用した分解、候補、出典、確信度、旧定義の所在 |
| [manifest.json](takao_kanji_completion/manifest.json) | 入力の固定版、集計 |
| [validation.json](takao_kanji_completion/validation.json) | 文字集合、部品参照、骨格、合成検証の集計 |
| [render_metrics.csv](takao_kanji_completion/render_metrics.csv) | 補完字ごとの共通規則による合成と Takao 輪郭の比較 |
| [preview.svg](takao_kanji_completion/preview.svg) | 代表字での Takao 輪郭と合成の比較 |

## 再実行

入力は Debian の `fonts-takao-mincho 00303.01-3`、和田研キットの `41b4b80b31c43342d1c59d3f46a322f8fb31244b`、BabelStone IDS の2025-06-27版、CJKVI IDS の `86b4d16159f0079437870408f0ca186e529015db`、KanjiVG の `9b39713b8901dbd8ac7fc69d27935168e3e44553`。TTF と IDS の SHA-256 はマニフェストにある。[Debian Takao 明朝](https://packages.debian.org/trixie/fonts-takao-mincho) · [BabelStone IDS.TXT](https://www.babelstone.co.uk/CJK/IDS.TXT) · [CJKVI の固定版](https://github.com/cjkvi/cjkvi-ids/tree/86b4d16159f0079437870408f0ca186e529015db) · [KanjiVG の固定版](https://github.com/KanjiVG/kanjivg/tree/9b39713b8901dbd8ac7fc69d27935168e3e44553)

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r takao_experiment/requirements.txt
source .venv/bin/activate
export OPENBLAS_NUM_THREADS=1

font=/path/to/TakaoMincho.ttf
wada=/path/to/wadalabfont
babel=/path/to/IDS.TXT
cjkvi=/path/to/cjkvi-ids/ids.txt
kanjivg=/path/to/kanjivg
out=takao_kanji_completion

python -m takao_experiment.kanji_complete \
  --font "$font" --wada "$wada" --babel "$babel" \
  --cjkvi "$cjkvi" --kanjivg "$kanjivg" --out "$out"
python -m takao_experiment.kanji_library "$out" \
  --font "$font" --wada "$wada" --jobs 12 --evaluate \
  --preview "$out/preview.svg" --characters '㐂㐆剝𠮟﨑疌粛辶'
python -m unittest takao_experiment.test_kanji_completion
```

`takao_components.json` の骨格は Takao 明朝の輪郭から生成した。Takao 明朝のライセンス本文は [IPA フォントライセンス](takao_experiment/IPA_Font_License_Agreement_v1.0.txt) にある。構造候補の出典は字ごとに `coverage.csv` に記録した。BabelStone は IDS ファイルの冒頭でデータの利用と書式の再利用を認めている。CJKVI の `ids.txt` は CHISE 由来で、その配布条件は GPLv2。KanjiVG は Ulrich Apel と貢献者による CC BY-SA 3.0 のデータで、参照したのは部品のグループと役割のラベル。[CJKVI の配布条件](https://github.com/cjkvi/cjkvi-ids#licenses) · [KanjiVG の配布条件](https://github.com/KanjiVG/kanjivg/blob/master/COPYING)
