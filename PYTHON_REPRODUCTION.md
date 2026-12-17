# 和田研フォントキットの Python 移植と Takao 実験の再現

前回の Takao 実験で UtiLisp/C が担当していたキットの読込、部品の展開、組合せの初期配置、明朝の肉付けを Python に移植した。EUC-JP のデータ、パックされた制御点と筆画、部品定義を元のキットから読み込む。組合せ式には演算子と部品名を保持し、前回と同じ条件で個別の配置補正を除いたうえで初期配置を計算する。JIS の字形変更、別符号の追加・復活と、対応する組合せ候補の扱いも引き継いだ。

- [実行手順](takao_experiment/README.md)
- [明朝の比較ビューア](takao_python_results/index.html)
- [ゴシックの比較ビューア](takao_python_gothic_results/index.html)
- [JIS 字形差の比較ビューア](takao_python_jis_results/index.html)
- [照合結果の JSON](takao_python_results/reproduction_comparison.json)
- [前回の実験報告](TAKAO_STUDY.md)

## 再現結果

| 実験 | 輪郭・復元骨格が一致 | 和田研部品・初期配置が一致 | 一般配置の分析対象 |
| --- | ---: | ---: | ---: |
| Takao 明朝 | 271/271 | 243/243 | 219 |
| Takao ゴシック | 68/68 | 63/63 | 51 |
| Takao 明朝の JIS 監査 | 245/245 | 202/202 | 38 |

3コーパスで、輪郭を再生成して比較した面積 IoU は全字で一致した。対称平均最近傍距離の字形別の差は、全モデルで最大約 `3.1 × 10⁻¹⁴` 単位だった。明朝の通常コーパスで既知の字体差を除いた219字では、中心線間距離の中央値は異方拡縮で **4.47**、アフィン変換で **4.14**、部品内部の変形で **3.56** 単位となり、前回と一致した。[明朝の指標](takao_python_results/glyph_metrics.csv) · [ゴシックの指標](takao_python_gothic_results/glyph_metrics.csv) · [JIS の指標](takao_python_jis_results/glyph_metrics.csv)

## 実装

- [データ読込](takao_experiment/wada_data.py) と [キットの組立](takao_experiment/wada_kit.py) が元データを読み、配置行列と部品の制御点・筆画を実験に渡す。
- [生成済みの Python 幾何コード](takao_experiment/_wada_port.py) と [計算の補助関数](takao_experiment/wada_runtime.py) が、旧キットの配置、交差判定、肉付けを実行する。[変換ツール](takao_experiment/wada_translate.py) で同梱の Python モジュールを再生成できる。変換はビルド時の工程であり、各実験は生成済みの Python 関数を実行する。
- 比較は和田研フォントキットのコミット `41b4b80b` と Debian の Takao `00303.01-3` を使用した。前回の UtiLisp/C `983c91ce` で保存した結果は照合基準として保管した。[キットの配布条件と出典](https://github.com/tanakat01/wadalabfont/blob/41b4b80b31c43342d1c59d3f46a322f8fb31244b/LICENSE.md)

## 比較の方法

コーパスごとに同じ TTF のハッシュ、和田研データのコミット、抽出・検証格子、文字集合を確認した。輪郭と復元骨格、和田研部品と初期配置、当てはめ、字体候補の JSON を字形単位で比較した。同じファイルにまとまる指標はバイト一致に加え、数値の絶対差を調べた。明朝の通常コーパスと高解像度確認ではそれぞれ 640/896 と 960/1120、JIS 監査では 448/672 の抽出・検証格子を使用した。

3コーパスで和田研との当てはめを行った文字を重複除去すると419字になる。419字すべてについて部品を再展開し、部品の制御点、筆画定義、初期配置行列が保存分解能で一致することを個別に確認した。実験の座標は 400 単位/em、制御点と行列の保存精度は小数第3位。

比較結果を自分で確認するには、プロジェクトルートから次のコマンドを実行できる。

```sh
python -m takao_experiment.compare_reproduction takao_results takao_python_results
python -m takao_experiment.compare_reproduction takao_gothic_results takao_python_gothic_results
python -m takao_experiment.compare_reproduction takao_jis_results takao_python_jis_results
```

## 追加検証

高解像度の35字では、復元した輪郭と骨格が35字すべて、和田研部品と初期配置が当てはめを行った33字すべてで前回と一致した。明朝の肉付けから中心線を取り直す22字の比較では、指標 CSV と骨格 JSON がバイト単位で一致した。[高解像度の前回結果](takao_hires_results/) · [高解像度の Python 再現結果](takao_python_hires_results/)

共通変形ルール、横画帯のルール、13字の合成例、271字の半径精密化の骨格と指標はバイト単位で一致した。精密化の位相診断は、保存した小数第3位の座標を再描画した結果を集計した。そこから再生成した「辻」の SVG も前回と一致した。[変形ルール](takao_python_results/deformation_rules.json) · [合成例](takao_python_results/composed_examples.json) · [半径精密化の指標](takao_python_results/radius_refinement.csv) · [「辻」の SVG](takao_python_results/rebuilt_u8fbb.svg)

回帰テスト11件を固定版の和田研データで実行した。旧処理系の実行ファイルを PATH に含めずに実験 CLI を実行し、横組み、縦組み、囲み、垂れ、繞の6字で骨格の復元と当てはめを確認した。変換ツールで生成した Python モジュールと同梱ファイルもバイト単位で一致した。

ゴシックの JIS 部品検証には、現行スクリプトが出力する抽出方法の欄がある。前回のファイルも収録していた4件では、比較指標と位相の値が一致した。

ゴシック68字の実行時間は Python 版で約487秒、前回は約175秒だった。明朝と JIS 監査の再実行では、同じ実験条件で文字集合を分割して並列に計算した。
