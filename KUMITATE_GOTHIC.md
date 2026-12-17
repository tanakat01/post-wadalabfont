# Kumitate Gothic / Kumitate Maru Gothic

和田研フォントキットの明朝部品と前回補完した明朝部品をゴシック用の骨格に変換し、Takao ゴシックを参照して組み合わせた。角ゴシックと丸ゴシックには同じ組立骨格を使った。両フォントとも Takao ゴシックと同じ11,462符号位置を収録し、漢字10,138字を含む。

| 成果物 | ファイル |
| --- | --- |
| 角ゴシック | [Kumitate Gothic Regular](kumitate_gothic/KumitateGothic-Regular.ttf) |
| 丸ゴシック | [Kumitate Maru Gothic Regular](kumitate_gothic/KumitateMaruGothic-Regular.ttf) |
| 試し刷り | [Takao・角・丸の比較](kumitate_gothic/specimen.png) · [「口」の左上の拡大](kumitate_gothic/corner_detail.png) |
| Takaoの参照骨格 | [骨格データ](takao_gothic_skeletons/reference_skeletons.jsonl.gz) · [字形別の再描画評価](takao_gothic_skeletons/reference_metrics.csv) · [集計](takao_gothic_skeletons/reference_manifest.json) |
| 明朝から変換したゴシック部品 | [ゴシック部品データ](kumitate_gothic/gothic_components.json.gz) |
| 角・丸で共有する組立骨格 | [組立骨格と生成経路](kumitate_gothic/combined_skeletons.jsonl.gz) |
| 組版実験 | [字ごとの比較](kumitate_gothic/glyph_quality.csv) · [等方拡縮の比較](kumitate_gothic/placement_study.csv) · [配置実験の集計](kumitate_gothic/placement_study.json) · [全生成経路の集計](kumitate_gothic/build_report.json) |
| 出力の読み戻し | [FreeType 実測](kumitate_gothic/freetype_all_glyphs.csv) · [検証結果](kumitate_gothic/verification.json) |

## Takao ゴシックの参照骨格

TrueType の二次曲線を 224 px の格子に描画し、ユークリッド距離変換とメディアル軸から、分岐・端点・閉路を含むグラフを得た。11,462符号位置を11,450グリフにまとめ、インクのある11,459符号位置を骨格化した。標準の解析窓からはみ出す字形は、作業窓に平行移動・等方拡縮してから元の座標に戻した。

グラフの枝には中心位置と局所半径 `[x, y, r]` を格納する。座標は 400 単位/em、X は右へ、Y は下へ増える。各点の円盤を掃引した輪郭を、別の 256 px 格子で原字と比較した。面積 IoU の中央値は0.934、下位5%点は0.914。小さな切れ目や穴の再構成には誤差が生じ、インクのある11,459符号位置のうち、面積の小さな成分を除く穴と連結成分の数が一致したのは8,757だった。[Takao ゴシックの Debian 配布](https://packages.debian.org/trixie/fonts-takao-gothic)

## 明朝部品のゴシック化

和田研キットの角ゴシック処理にある `rm-geta` を明朝の部品へ適用し、接続先のある縦画の端を合わせた。横画・縦画は接続端を維持できる範囲で水平・垂直にそろえ、点は短い曲線、曲がりや払いは筆画型ごとの曲線にした。はねが線幅に対して短い場合は、終端の方向を保って延ばした。明朝の抑揚に代えて一画の中をほぼ一定幅で描く。旧データのうち中心線を取得できる2,665部品では筆画型を使い、輪郭で定義された旧2部品と、前回補完した238部品ではメディアル軸を使った。後者では輪郭の角に由来する短い枝を落とし、離れた点を残した。接続位置の調整が1,875画、メディアル軸の枝の削減が4,023本だった。[和田研旧配布ページ](https://www.tanaka.ecc.u-tokyo.ac.jp/ktanaka/Font/) · [角ゴシックの旧実装](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/lisp/gothic.l) · [丸ゴシックの旧実装](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/kit/lisp/naal.l)

## 組版と筆画端

横組み・縦組み・囲み・重ねの木を明朝の組合せから再利用した。Unicode 値を13で割った余りが0の漢字から、組合せ型ごとの主軸配分を推定した。部品の縦横比や塗り密度を初期寸法に使い、参照輪郭の塗りの谷を使って境界を探す。字ごとの移動量は、生成時に参照輪郭と照合して求める。既存の組合せデータに字ごとの配置補正を追加する必要はない。

画の局所変形は、接線方向が近い参照骨格にだけ最大6設計単位引き寄せる。共通の端点を持つ画は接続位置を共有したまま移動し、直線画は直線のまま端点を動かす。合成した角版の IoU が0.78以上で、意味のある穴と連結成分の数が一致した字は、変換した部品の中心線から輪郭を引いた。

角版の矩形と丸版の円弧は、外に開いた筆画端だけに付けた。「口」の左上のような二画の接合には、両方が始点でも両側から端を張り出させず、一つの接合形状でつないだ。角版では外角を立て、丸版では外角だけを丸める。別の画の軸に入るT字の端も接合として扱う。筆画から塗り領域を得る方法として、法線方向への展開と曲率・接合の問題を扱う Levien と Uguray の資料も参照した。[GPU-friendly Stroke Expansion, HPG 2024](https://linebender.org/gpu-stroke-expansion-paper/)

部品だけで基準を満たさない字では、部品骨格との対応が十分に見つかった参照骨格を、対応する部品の側に最大3.4設計単位寄せた。接続点は固定し、補完後の輪郭を再検査した。部品の対応が弱い字は参照骨格を使った。これらは局所半径付き骨格から円盤掃引で輪郭を起こし、丸版では線幅に応じて輪郭の角を丸めた。穴や接続が変わる場合は丸めを弱めた。骨格からの復元で細い接続が失われる場合には、参照輪郭に近い境界で修正した。修正しても検査を通らない場合は Takao の輪郭を使用した。かな・英数・記号では Takao の参照骨格を使い、必要に応じて輪郭を使用した。

JSONL の `source` は部品骨格による生成 (`converted-components`)、部品と参照骨格の併用 (`components-and-reference`)、参照骨格による生成 (`reference-skeleton`)、Takao 輪郭の使用 (`source-outline`)、空白 (`blank`) を表す。`square` と `round` はそれぞれ輪郭化の経路を記録する。部品と参照骨格から作った字は `paths` に両版共通の座標を持つ。参照骨格だけを使った字は `reference` から同名のグラフを参照できる。

## 漢字の生成経路

輪郭 IoU は、Takao との塗り領域の共通部分を和集合の面積で割った値。部品の縦横比を保存する配置、縦横別の拡縮、画の局所変形の3段階を、全漢字で同じ参照・同じ格子で比較した。

| 部品の変形 | 漢字10,138字の IoU 中央値 | 配分規則の推定に使用しなかった9,402字の中央値 |
| --- | ---: | ---: |
| 平行移動と等方拡縮 | 0.408 | 0.408 |
| 平行移動と縦横別の拡縮 | 0.614 | 0.614 |
| 筆画単位の局所変形も適用 | 0.704 | 0.704 |

等方拡縮で IoU が0.78以上になり、穴と連結成分の数も一致したのは16字。等方拡縮に対して縦横別拡縮で IoU が0.005以上改善したのは9,753字で、さらに画の局所変形で0.005以上改善したのは10,118字だった。

| 字 | 等方配置 | 縦横別 | 局所変形 | 採用した経路 |
| --- | ---: | ---: | ---: | --- |
| 一 | 0.790 | 0.839 | 0.793 | 初期配置で一画を組む |
| 囗 | 0.780 | 0.897 | 0.861 | 縦横別の拡縮で字面を合わせる |
| 口 | 0.585 | 0.739 | 0.811 | 各画を動かし、四隅を接合でつなぐ |
| 田 | 0.727 | 0.801 | 0.842 | 参照骨格を併用して内部の白抜きを保つ |
| 永 | 0.225 | 0.283 | 0.319 | 参照骨格から再描画する |
| 齢 | 0.379 | 0.595 | 0.690 | Takao の輪郭を使い、丸版で外角を丸める |

| 骨格・輪郭の由来 | 字数 |
| --- | ---: |
| 明朝由来のゴシック部品だけ | 594 |
| 部品骨格と Takao の参照骨格の併用 | 7,681 |
| Takao の参照骨格 | 1,047 |
| Takao の輪郭 | 816 |

部品だけで採用できた594字のうち、589字で筆画単位の局所変形を採用した。最終の輪郭を出力前の格子で比べた漢字の IoU 中央値は、角版0.924、丸版0.919だった。角版のうち2,024漢字で、円盤掃引後に参照輪郭を用いた境界修正も行った。角版で Takao の輪郭を使用した816漢字のうち、790字は丸版で輪郭を丸め、26字は原字の輪郭を使った。非漢字は、参照骨格1,314字、Takao の輪郭7字、空白3字。縦組みなどに使われる未符号化グリフ1,278個の `glyf` レコードは Takao から継承した。

## TrueType を読み戻した検証

両フォントの文字マップ、全グリフの横送り・縦送り、GSUB・GDEF は Takao ゴシックと一致した。FreeType で 144 px/em と 36 px/em の全11,462符号位置を描画し、Takao で見える文字の描画欠落は両版とも0件だった。縦組みの試験文は3書体とも同じ864 pxだった。144 px/em では漢字10,075字の描画に角版と丸版の差があった。

| Takao に対する漢字の IoU 中央値 | 角 | 丸 |
| --- | ---: | ---: |
| 144 px/em | 0.878 | 0.878 |
| 36 px/em | 0.849 | 0.846 |

これらは出力した TTF の実測値で、256 px の格子で比較した生成途中の輪郭とは測定条件が異なる。接合のテストでは、二画とも始点である角を、一続きの画の曲がりと同じ輪郭になることを角版と丸版の両方で確認した。T字接合と独立した筆画端の描き分けもテストした。

## 再生成

入力は Debian の `fonts-takao-gothic` と `fonts-takao-mincho` の 00303.01-3、和田研キットは `41b4b80b31c43342d1c59d3f46a322f8fb31244b`。Python 3.12 と [依存ライブラリ](takao_experiment/requirements.txt) を用意する。`atlas` は [Kumitate Mincho の再生成手順](KUMITATE_MINCHO.md) で `mincho_composition` が作るディレクトリ。

```sh
gothic=/path/to/TakaoGothic.ttf
wada=/path/to/wadalabfont
atlas=/path/to/mincho-atlas
reference=takao_gothic_skeletons
out=kumitate_gothic
parts=$out/gothic_components.json.gz
export OPENBLAS_NUM_THREADS=1

python -m takao_experiment.gothic_reference --font "$gothic" --out "$reference" --jobs 16
python -m takao_experiment.gothic_parts --wada "$wada" --library takao_kanji_completion \
  --atlas "$atlas" --out "$parts" --jobs 16
python -m takao_experiment.gothic_font --font "$gothic" --atlas "$atlas" \
  --parts "$parts" --reference "$reference" --out "$out" --jobs 16
python -m takao_experiment.gothic_study --font "$gothic" --atlas "$atlas" \
  --parts "$parts" --reference "$reference" --out "$out" --jobs 16
python -m takao_experiment.gothic_verify --font "$gothic" --out "$out" --jobs 16
python -m unittest takao_experiment.test_gothic
```

派生フォントには [IPA フォントライセンス v1.0](kumitate_gothic/IPA_Font_License_Agreement_v1.0.txt) と [和田研の配布条件](kumitate_gothic/Wadalab-LICENSE.md) を添付した。Takao ゴシックに戻す場合は試作のフォントをアンインストールし、Debian 配布の `TakaoGothic.ttf` を選ぶ。元の IPA ゴシックに置き換える場合は、公式配布の `ipag00303.zip` を展開し、`ipag.ttf` をインストールして、文書の書体を「IPAゴシック」に変更する。[IPAゴシック公式配布](https://moji.or.jp/ipafont/ipa00303/) · [Takao のライセンス本文](https://sources.debian.org/src/fonts-takao/00303.01-3/IPA_Font_License_Agreement_v1.0.txt)
