# Kumitate Mincho

和田研キットの部品と、前回作成した Takao 明朝由来の骨格部品から、固定ウェイトの明朝体を試作した。収録範囲は Takao 明朝と同じ11,462符号位置で、漢字10,138字と非漢字1,324字を含む。かな・英数字・記号は Takao 明朝の輪郭・ヒンティング・字幅を使用した。全字の横送り・縦送り、文字マップ、GSUB、GDEF を保った。

| ウェイト | TTF | 輪郭移動の基準量（400単位/em、横・縦） |
| --- | --- | ---: |
| Light 300 | [Kumitate Mincho Light](kumitate_mincho/KumitateMincho-Light.ttf) | −2.20、−0.78 |
| Regular 400 | [Kumitate Mincho Regular](kumitate_mincho/KumitateMincho-Regular.ttf) | 0、0 |
| SemiBold 600 | [Kumitate Mincho SemiBold](kumitate_mincho/KumitateMincho-SemiBold.ttf) | +3.80、+1.48 |

[試し刷り](kumitate_mincho/weight_specimen.png) · [字形別の組合せ評価](kumitate_mincho/glyph_quality.csv) · [FreeType の実測 192 px/em](kumitate_mincho/freetype_all_glyphs.csv) · [FreeType の実測 36 px/em](kumitate_mincho/freetype_text_size.csv) · [検証結果の集計](kumitate_mincho/build_report.json)

## 組合せと変形

1. 和田研の既存組合せと前回の推定データを、横組み、縦組み、囲み、重なりの構造に展開した。和田研の部品2,667点と新しい骨格238点を輪郭化して再利用した。旧部品のうち2点は旧中心線から輪郭を描いた。
2. 横組み・縦組みでは、部品の縦横比と塗りの密度を使って軸方向の配分を予測し、Takao の塗り領域の谷で部品の境界を探した。囲みは外周と離れた塗りの領域から内側の部品を初期配置した。Unicode の値を13で割った余りが0の漢字だけで主軸配分の倍率を推定し、共通規則として適用した。
3. 部品ごとに平行移動と X・Y 拡縮を試し、Takao の塗りとの重複を増やした。横組み・縦組みでは、塗り分布の分位点を合わせる単調な区分線形変形も試し、面積 IoU が改善した変形を採用した。文字ごとの変換量は生成時に計算する。前回の組合せデータの表現はそのまま使える。
4. Regular の出力では、合成輪郭と Takao の輪郭の距離差を、Takao の二次ベジェ制御点を動かす方向と量に使った。筆画端や輪郭の接続を守るため移動量を制限し、合成の一致度が低い字や、穴・連結成分が変わる字は Takao の輪郭を使用した。これは部品の影響を取り入れた目標輪郭の変形で、部品輪郭だけによる再構成の精度は別に集計した。
5. Light と SemiBold は、明朝の縦画と横画の差を保つため、横と縦で異なる量だけ輪郭を動かした。穴や接続が変化する場合は、さらに細かい格子で確認しつつ変位を弱めた。形を保てない字には Regular の輪郭を使用した。FreeType で TTF を読み戻し、太さ順も塗り面積で検証した。

## 実測

| 組合せがある10,084字での輪郭比較 | 面積 IoU の中央値 |
| --- | ---: |
| 初期配置 | 0.254 |
| 部品ごとの平行移動・異方拡縮 | 0.463 |
| 部品内部の単調な変形も適用 | 0.472 |

共通規則の推定に使わなかった9,352字でも、中央値は0.254から0.472へ上がった。共通の主軸配分倍率を外して同じ局所適合を試した288字では、倍率の有無で中央値はともに0.476だった。主な改善は、字面に合わせた部品ごとの配置と拡縮から得られた。[学習した配分規則](kumitate_mincho/shared_layout_rules.json)

Regular では漢字8,265字に組合せ結果から得た輪郭変形を採用し、1,873字に Takao の輪郭を使用した。借用した漢字は適合不足872字、輪郭の穴・接続や内部の一致度を守る判定で918字、FreeType の実描画の判定で83字だった。輪郭変形を採用した字でも、実描画を改善する場合は元のヒンティングを使った。

| FreeType での全字検証 | 192 px/em | 36 px/em |
| --- | ---: | ---: |
| Regular の漢字の IoU 中央値 | 0.957 | 0.965 |
| Regular の漢字の IoU 最小値 | 0.900 | 0.720 |
| Light の漢字の塗り面積中央値（Regular 比） | 84.2% | 85.6% |
| SemiBold の漢字の塗り面積中央値（Regular 比） | 113.4% | 112.3% |
| Light、Regular、SemiBold の塗り面積が順に増えた漢字 | 9,002字 | 8,940字 |
| 太さ順の逆転 | 0字 | 0字 |

同じ太さに留まった字では、穴・接続と描画時の面積順を優先した。両サイズで非漢字1,324字の描画は参照と一致した。縦組みの試験文では3ウェイトの送り量が参照と同じだった。

## 再生成

入力の Takao 明朝は Debian の fonts-takao-mincho 00303.01-3。和田研は 41b4b80b31c43342d1c59d3f46a322f8fb31244b。全字の組合せと新規部品を作る手順は [漢字組合せデータの補完](TAKAO_KANJI_COMPLETION.md) にまとめた。以下のコマンドはプロジェクトのルートで、Python 3.12 と [実験の依存ライブラリ](takao_experiment/requirements.txt) を用意して実行する。[Takao 明朝の配布元](https://packages.debian.org/trixie/fonts-takao-mincho)

```sh
font=/path/to/TakaoMincho.ttf
wada=/path/to/wadalabfont
atlas=$(mktemp -d)
out=kumitate_mincho
export OPENBLAS_NUM_THREADS=1

python -m takao_experiment.mincho_composition \
  --font "$font" --wada "$wada" --library takao_kanji_completion \
  --out "$atlas" --jobs 16
python -m takao_experiment.mincho_font \
  --font "$font" --library takao_kanji_completion --atlas "$atlas" \
  --out "$out" --jobs 16
python -m takao_experiment.mincho_specimen --font "$font" --out "$out"
python -m unittest takao_experiment.test_mincho_font
```

試作のフォントには [IPA フォントライセンス v1.0](kumitate_mincho/IPA_Font_License_Agreement_v1.0.txt) を添付した。派生元の Takao 明朝へ戻す場合は Kumitate Mincho をアンインストールして Debian 配布の TakaoMincho.ttf を選ぶ。元の IPA 明朝に置き換える場合は、公式配布の ipam00303.zip を展開し、ipam.ttf をインストールして文書の書体を「IPA明朝」に変更する。[IPA 明朝の公式配布](https://moji.or.jp/ipafont/ipa00303/) · [Takao のライセンス本文](https://sources.debian.org/src/fonts-takao/00303.01-3/IPA_Font_License_Agreement_v1.0.txt)
