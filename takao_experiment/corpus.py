"""Compounds selected for repeated roles, plus individual glyph controls."""


FAMILIES = {
    "にんべん": "仁仕他付休仮仲件任伏伝伸伺似住位体何作使供例依侍価信保側候倒健化仏但",
    "きへん": "林村材杉杖杓松板析枯枝柄枠柱柿栓校株根桜検械植相格椅極構様横機橋榊楓",
    "上下と反復": "品晶昌森炎器岩男茶杏呂羽朋兜圭奎右有父左若苗苦呉磊轟鬱幽來夾巫",
    "くにがまえ": "囚四回因団囲図囹固国圃圄圏園圓圈圖團困圍國",
    "もんがまえ": "閃閉開閏閑間閔閘関閣閥閨閭閲閻闇闊闘問聞閾闕閂",
    "たれ": "広店座底庁府度唐庭庫庶康廊廃庸庇庵灰痕疼痛療病症疲疾尼尽尾局屋届",
    "しんにょう": "近進返辺追過運道通遠遊速送迎透連達逓辻込迂迄迅述迷退逃逆造逢遍遭遮避辿遡遜遼邉邊邁逹逎",
    "JIS字形対照": "噌曽曾祇祁祢榊神社禰葛褐芦櫛餌飴餅饗這謎鴎鷗唖啞倶俱剥剝呑吞",
    "単字・対照": "一二十口日木月人入米永山川火水心門あアの鬱令骨食直",
}


def select(characters=None):
    selected = dict.fromkeys(characters) if characters is not None else {}
    for family, sample in FAMILIES.items():
        for character in sample:
            if characters is None or character in selected:
                if selected.get(character) is None:
                    selected[character] = family
    return {character: family or "追加" for character, family in selected.items()}
