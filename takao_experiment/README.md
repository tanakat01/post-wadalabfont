# Takao 輪郭と和田研部品の実験手順

Python 版の結果は [再現結果](../PYTHON_REPRODUCTION.md) と [明朝の比較画面](../takao_python_results/index.html) にまとめた。前回の実験の分析は [実験報告](../TAKAO_STUDY.md) にある。下記のコマンドはプロジェクトのルートから実行する。

Takao 明朝の全漢字と和田研キットを照合した補完データは [漢字組合せデータの補完](../TAKAO_KANJI_COMPLETION.md) にまとめた。

そのデータで全収録文字を組み立てた3ウェイトの試作と、輪郭・太さの評価は [Kumitate Mincho](../KUMITATE_MINCHO.md) にまとめた。

## 入力

- `TakaoMincho.ttf` と `TakaoGothic.ttf` は Debian の `00303.01-3` 配布物を使用した。フォント内部の版はいずれも `003.03.01`。参照フォントのハッシュ・字面座標・抽出解像度は各結果ディレクトリの `manifest.json` にある。[明朝パッケージ](https://packages.debian.org/trixie/fonts-takao-mincho) · [ゴシックパッケージ](https://packages.debian.org/trixie/fonts-takao-gothic) · [同梱ライセンス](IPA_Font_License_Agreement_v1.0.txt)
- 和田研フォントキットは `41b4b80b31c43342d1c59d3f46a322f8fb31244b` を用意する。Python で元の EUC-JP データとパックデータを読み、組合せ用の配置パッチを除いて部品展開・配置計算・明朝の肉付けを行う。実行に UtiLisp/C は不要。[和田研フォントキット](https://github.com/tanakat01/wadalabfont/tree/41b4b80b31c43342d1c59d3f46a322f8fb31244b) · [キットの配布条件と出典](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/LICENSE.md)
- `jis_reference.json` は例示字形変更、別符号の追加・復活を区別する台帳。取得済みの比較資料HTMLから `python -m takao_experiment.jis jis2000-2004.html jis_restore.html` で再生成できる。元の区点と JIS 16進コードの記載が食い違う「辿」は、`4329` と Unicode `U+8FBF` に一致する 1-35-09 を採用し、元の記載も残した。[JIS 字形変更一覧](https://www.asahi-net.or.jp/~ax2s-kmtn/ref/jisrev.html) · [文字情報基盤の「辿」](https://moji.or.jp/mojikibansearch/info?MJ%E6%96%87%E5%AD%97%E5%9B%B3%E5%BD%A2%E5%90%8D=MJ025768)

## 生成と検証

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r takao_experiment/requirements.txt
source .venv/bin/activate

wada_root=/path/to/wadalabfont
mincho_ttf=/path/to/TakaoMincho.ttf
gothic_ttf=/path/to/TakaoGothic.ttf
main=takao_python_results
gothic=takao_python_gothic_results
jis=takao_python_jis_results
fine=$(mktemp -d)
gothic_chars='明化休仁信林村桜植極品晶森器囚回因固国困園圄間問閣閘閨闘閂関闇尼尾灰広店庇近道運造迎辺辻迂迄逢辿遡遜邁邉邊較體噌祇祁榊葛鴎鷗剥剝あア一鬱'
fine_chars='明仁休林校相品晶森器回囚国困圄問閣闕閂尼尾広庇近造辻迂逢祇噌榊葛鬱あア'
export OPENBLAS_NUM_THREADS=1

python -m takao_experiment.run --font "$mincho_ttf" --wada "$wada_root" \
  --out "$main" --size 640 --evaluate-size 896
python -m takao_experiment.run --font "$gothic_ttf" --wada "$wada_root" \
  --characters "$gothic_chars" --out "$gothic" --size 640 --evaluate-size 896
python -m takao_experiment.run --font "$mincho_ttf" --wada "$wada_root" \
  --jis-audit --out "$jis" --size 448 --evaluate-size 672
python -m takao_experiment.run --font "$mincho_ttf" --wada "$wada_root" \
  --characters "$fine_chars" --out "$fine" --size 960 --evaluate-size 1120

python -m takao_experiment.within_font "$main"
python -m takao_experiment.within_font "$gothic"
python -m takao_experiment.rules train "$main" --unseen-components
python -m takao_experiment.landmarks "$main"
python -m takao_experiment.compact "$main"
python -m takao_experiment.precision "$main" --all
python -m takao_experiment.validate_history "$main" --font "$mincho_ttf" --wada "$wada_root"
python -m takao_experiment.validate_history "$gothic" --font "$gothic_ttf" --wada "$wada_root"
python -m takao_experiment.validate_history "$jis" --font "$mincho_ttf" --wada "$wada_root"
python -m takao_experiment.wada_ink "$main" --wada "$wada_root"
python -m takao_experiment.checks resolution "$main" "$fine"
python -m takao_experiment.checks transfer "$main/deformation_rules.json" "$gothic" "$main/cross_typeface.csv"
for study in "$main" "$gothic" "$jis"; do
  python -m takao_experiment.render "$study"
done
python -m unittest takao_experiment.test_experiment -v
```

短い確認では `run` に `--characters '明品国問閣辻噌'` を指定する。

保存済みの骨格 JSON だけを使い、元の TTF にアクセスせずに輪郭 SVG を再生成する。

```sh
python -m takao_experiment.rebuild "$main/glyphs/u8fbb.json" /tmp/reconstructed-shape.svg
python -m takao_experiment.rebuild "$main/radius_refined_skeletons.json" \
  /tmp/precise-shape.svg --character 辻 --size 1120
```

共通ルールだけで骨格を合成する CLI は Takao のアウトラインを入力に取らない。字体を指定するときは、`--structures` に Unicode 文字から構造式への JSON を渡す。例えば `{"辻":["nyou","旧しんにゅう","十"]}` のように書く。`jis_selected_structures.json` には実測で調べた字体の構造式を集めた。

```sh
python -m takao_experiment.rules predict --rules "$main/deformation_rules.json" \
  --wada "$wada_root" --characters '明品国問閣尼尾近造辻噌祇鷗' \
  --structures "$main/jis_selected_structures.json" \
  --candidate-warps --landmark-rules "$main/landmark_rules.json" --out "$main/composed_examples.json"
```

## 和田研側の Python 実装

`wada_data.py` と `wada_kit.py` がキットのデータを読み、`_wada_port.py` が配置と描画の関数を実行する。実験中の入力は固定版のデータファイルと Takao の TTF。旧幾何ソースを Python に変換済みの `_wada_port.py` を同梱している。元ソースとの対応を調べる場合は、同じコミットのキットから Python で再生成できる。

```sh
python -m takao_experiment.wada_translate "$wada_root" --out /tmp/wada-port.py
cmp takao_experiment/_wada_port.py /tmp/wada-port.py
```

## データと指標

- `glyphs/u*.json` は Unicode の文字、参照フォントの glyph ID、JIS の履歴、復元骨格、原輪郭と再生成輪郭、各モデルの配置済み骨格を収める。骨格の `nodes` と `edges` のサンプルは `[x,y,r]` で、`r` は内接円の半径。位置と半径は 400 単位/em、正の Y は下向き。再生成輪郭は閉じた折線列で、穴は輪郭の入れ子から判定する。
- `glyph_metrics.csv` の `validation_iou` は抽出と異なる解像度で `[x,y,r]` を描き直したときの面積 IoU。`vector_iou` は再生成輪郭を塗り直した比較。`*_mean` は中心線間の対称平均最近傍距離で、小さいほど近い。
- `part_library.json` は Takao の字から独立した塗り領域として取り出せた同じ部品のうち、縦横比と大きさが群の中央に近い一例を収める。`normalized_paths` の位置・半径は同じ比率で変換済み。`within_font_metrics.csv` は実在する別の字の部品を移して比較した結果。
- `variant_metrics.csv` の点の個数は字面左上の独立領域から推定する。`historical_candidates.csv` は別部品を試した際の比較値。規格で変更された文字と、幾何上の根拠から点の個数が違うと分かった文字は、一般の配置・変形ルールの学習対象から外す。
- `deformation_rules.json` は構造上の役割と部品の形から共通の変換量を返す。`rule_validation.csv` の `shared_selective` は外側の評価字を使わず、学習側を再分割してどの役割に変形を許すか決めた結果。`landmark_rules.json` は外枠と上・下の横画帯を区別する実験用規則。
