# 和田研フォント再構築 / post-wadalabfont

[和田研フォントキット](https://github.com/tanakat01/wadalabfont)の部品骨格と組合せを引き継ぎ、Python で日本語フォントの生成を再現する実験プロジェクトです。組合せデータを部品参照と構造演算子で表し、Takao の輪郭と骨格を参照して配置や変形を評価しています。

**[プロジェクトサイト・試し刷り](https://tanakat01.github.io/post-wadalabfont/)**

## 試作フォント

| 書体 | TrueType | 制作記録 |
| --- | --- | --- |
| 組立明朝 | [Light](https://tanakat01.github.io/post-wadalabfont/kumitate_mincho/KumitateMincho-Light.ttf) · [Regular](https://tanakat01.github.io/post-wadalabfont/kumitate_mincho/KumitateMincho-Regular.ttf) · [SemiBold](https://tanakat01.github.io/post-wadalabfont/kumitate_mincho/KumitateMincho-SemiBold.ttf) | [生成方法と評価](KUMITATE_MINCHO.md) |
| 組立ゴシック | [角](https://tanakat01.github.io/post-wadalabfont/kumitate_gothic/KumitateGothic-Regular.ttf) · [丸](https://tanakat01.github.io/post-wadalabfont/kumitate_gothic/KumitateMaruGothic-Regular.ttf) | [生成方法と評価](KUMITATE_GOTHIC.md) |

各試作は Takao と同じ11,462符号位置を収録しています。生成規則や実測値とともに、参照骨格や輪郭を使った字も記録しています。[明朝の試し刷り](kumitate_mincho/weight_specimen.png) · [角・丸ゴシックの試し刷り](kumitate_gothic/specimen.png) · [「口」の左上の拡大](kumitate_gothic/corner_detail.png)

## データと実験

- [設計と先行研究](DESIGN.md) · [Takao の輪郭と骨格の分析](TAKAO_STUDY.md)
- [Python 移植と旧版の再現](PYTHON_REPRODUCTION.md) · [Python の実行手順](takao_experiment/README.md)
- [漢字組合せデータの補完](TAKAO_KANJI_COMPLETION.md) · [組合せ表](takao_kanji_completion/recipes.json) · [追加部品の骨格](takao_kanji_completion/takao_components.json)
- [Takao ゴシックの参照骨格](takao_gothic_skeletons/reference_skeletons.jsonl.gz) · [明朝由来のゴシック部品](kumitate_gothic/gothic_components.json.gz) · [角・丸の共通組立骨格](kumitate_gothic/combined_skeletons.jsonl.gz)
- ブラウザーで比較する [明朝](https://tanakat01.github.io/post-wadalabfont/takao_python_results/) · [ゴシック](https://tanakat01.github.io/post-wadalabfont/takao_python_gothic_results/) · [JIS 字形差](https://tanakat01.github.io/post-wadalabfont/takao_python_jis_results/)

## 出典と配布条件

試作 TTF と Takao 由来の輪郭・骨格には、[IPA フォントライセンス v1.0](takao_experiment/IPA_Font_License_Agreement_v1.0.txt)を添付しています。試作フォントを Takao や元の IPA フォントへ置き換える手順は、[明朝の制作記録](KUMITATE_MINCHO.md#再生成)と[ゴシックの制作記録](KUMITATE_GOTHIC.md#再生成)にあります。

旧キットに由来する部品と処理には[和田研フォントキットの配布条件](kumitate_gothic/Wadalab-LICENSE.md)を参照してください。組合せ候補の参照元と条件は[漢字組合せデータの報告](TAKAO_KANJI_COMPLETION.md)に記録しています。
