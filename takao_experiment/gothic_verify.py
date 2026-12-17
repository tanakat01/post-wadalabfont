"""Check the saved Gothic faces and render a side-by-side specimen."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from pathlib import Path

from fontTools.ttLib import TTFont
import numpy as np
from PIL import Image, ImageDraw, ImageFont, features

from .gothic_font import FAMILIES
from .kanji_inventory import ideographs
from .mincho_verify import bitmap, compare
from .run import csv_write, json_write


SIZES = (144,36)
FACES = None


def check_sfnt(source, outputs):
    font = TTFont(source)
    cmap = font.getBestCmap()
    encoded = set(cmap.values())
    signatures = {}
    for style, path in outputs.items():
        output = TTFont(path,checkChecksums=2)
        if output['name'].getDebugName(1)!=FAMILIES[style][0] or output['name'].getDebugName(6)!=FAMILIES[style][1]:
            raise ValueError(f'{style} has unexpected installed font names')
        assert output.getBestCmap()==cmap
        assert output.getGlyphOrder()==font.getGlyphOrder()
        for tag in ('cmap','GSUB','GDEF','gasp','fpgm','prep','cvt '):
            assert output.getTableData(tag)==font.getTableData(tag), (style,tag)
        for tag in ('hmtx','vmtx'):
            assert {name:entry[0] for name,entry in output[tag].metrics.items()}=={
                name:entry[0] for name,entry in font[tag].metrics.items()},(style,tag)
        for name in set(font.getGlyphOrder())-encoded:
            assert output['glyf'][name].compile(output['glyf'])==font['glyf'][name].compile(font['glyf']), (style,name)
        for name in encoded:
            assert bool(output['glyf'][name].numberOfContours)==bool(font['glyf'][name].numberOfContours), (style,name)
        signatures[style] = {'family':FAMILIES[style][0],'postscript_name':FAMILIES[style][1],
                             'glyph_ids':len(output.getGlyphOrder()),'glyphs_encoded':len(encoded),
                             'unencoded_glyphs_preserved':len(output.getGlyphOrder())-len(encoded)}
    return cmap,signatures


def init_raster(fonts):
    global FACES
    FACES = {size:{name:ImageFont.truetype(str(path),size) for name,path in fonts.items()} for size in SIZES}


def glyph_check(item):
    code,name,han = item
    character = chr(code)
    data = {'codepoint':f'U+{code:04X}','character':character,'glyph':name,'han':han}
    for size,faces in FACES.items():
        render = {style:bitmap(face,character) for style,face in faces.items()}
        original = render['Takao']
        for style in ('Square','Round'):
            data[f'{style.lower()}_iou_{size}'] = compare(original,render[style])
            data[f'{style.lower()}_ink_{size}'] = int(render[style][0].sum())
        data[f'takao_ink_{size}'] = int(original[0].sum())
        data[f'caps_iou_{size}'] = compare(render['Square'],render['Round'])
    return data


def raster_summary(rows):
    result = {}
    for size in SIZES:
        sizes = {}
        for group, subset in [('all',rows),('han',[r for r in rows if r['han']])]:
            ink = [r for r in subset if r[f'takao_ink_{size}']>0]
            sizes[group] = dict(ink=len(ink),
                                square_missing=sum(r[f'square_ink_{size}']==0 for r in ink),
                                round_missing=sum(r[f'round_ink_{size}']==0 for r in ink),
                                style_difference=sum(r[f'caps_iou_{size}']<1 for r in ink))
            for style in ('square','round','caps'):
                values = np.array([row[f'{style}_iou_{size}'] for row in ink])
                sizes[group][style] = {'median':float(np.median(values)),'p05':float(np.quantile(values,.05)),
                                       'min':float(min(values))}
        result[str(size)] = sizes
    return result


def specimen(output, fonts):
    width,height = 1530,1290
    image = Image.new('RGB',(width,height),'#faf8f2')
    draw = ImageDraw.Draw(image)
    base = fonts['Takao']
    label = ImageFont.truetype(str(base),23)
    title = ImageFont.truetype(str(base),40)
    ink,subtle,rule = '#222733','#465362','#d5d8d2'
    draw.text((55,42),'組立ゴシック　角と丸の試し刷り',fill=ink,font=title)
    rows = [('Takao','Takao ゴシック  ・  参照'),('Square','Kumitate Gothic  ・  角'),
            ('Round','Kumitate Maru Gothic  ・  丸')]
    for index,(style,description) in enumerate(rows):
        top = 123+index*315
        draw.line((55,top,width-55,top),fill=rule,width=2)
        draw.text((55,top+20),description,fill=subtle,font=label)
        large = ImageFont.truetype(str(fonts[style]),82)
        body = ImageFont.truetype(str(fonts[style]),41)
        draw.text((55,top+49),'一口永田門 京語書道 髙辻葛',fill=ink,font=large)
        draw.text((55,top+164),'明朝の部品骨格を組み合わせて、角と丸のゴシックを作る。',fill=ink,font=body)
        draw.text((55,top+229),'あいうえお　アイウエオ　日本語組版　Gothic 0123456789',fill=ink,font=body)
    draw.line((55,1081,width-55,1081),fill=rule,width=2)
    draw.text((55,1105),'同じ骨格からの描き分け　　角 / 丸',font=label,fill=subtle)
    for column,character in enumerate('一口円田川'):
        x=45+column*291
        for offset,style in [(0,'Square'),(126,'Round')]:
            face = ImageFont.truetype(str(fonts[style]),105)
            draw.text((x+offset,1140),character,fill=ink,font=face)
    image.save(output/'specimen.png')


def corner_detail(output, fonts):
    image = Image.new('RGB',(1190,545),'#faf8f2')
    draw = ImageDraw.Draw(image)
    base = str(fonts['Takao'])
    title = ImageFont.truetype(base,33)
    label = ImageFont.truetype(base,22)
    draw.text((34,28),'「口」の左上　横画と縦画の接合',fill='#222733',font=title)
    for index,(style,name) in enumerate((('Takao','Takao ゴシック'),('Square','Kumitate Gothic　角'),
                                         ('Round','Kumitate Maru Gothic　丸'))):
        left = 34+index*385
        draw.text((left,95),name,fill='#465362',font=label)
        draw.line((left,130,left+351,130),fill='#d5d8d2',width=2)
        typeface = ImageFont.truetype(str(fonts[style]),390)
        glyph = Image.new('L',(500,500),0)
        ImageDraw.Draw(glyph).text((0,0),'口',font=typeface,fill=255)
        glyph = glyph.crop(glyph.getbbox())
        small = glyph.copy()
        small.thumbnail((99,99),Image.Resampling.LANCZOS)
        draw.rectangle((left+121,159,left+344,382),fill='#f0eee7')
        corner = Image.new('L',(223,223),0)
        crop = glyph.crop((0,0,91,91)).resize((182,182),Image.Resampling.LANCZOS)
        corner.paste(crop,(19,19))
        image.paste('#222733',(left+121,159,left+344,382),mask=corner)
        image.paste('#222733',(left,189,left+small.width,189+small.height),mask=small)
    draw.text((34,434),'全字形と左上の拡大。角版は直角、丸版は接合の外側だけを丸める。',fill='#465362',font=label)
    image.save(output/'corner_detail.png')


def run(args):
    outputs = {style:args.out/f'{ps}.ttf' for style,(_,ps) in FAMILIES.items()}
    cmap,structural = check_sfnt(args.font,outputs)
    fonts = {'Takao':args.font,**outputs}
    han = {ord(char) for char in ideographs(cmap)}
    work = [(code,name,code in han) for code,name in sorted(cmap.items())]
    with ProcessPoolExecutor(max_workers=max(1,args.jobs),initializer=init_raster,initargs=(fonts,)) as pool:
        rows = list(pool.map(glyph_check,work,chunksize=32))
    table = {}
    with (args.out/'glyph_quality.csv').open(newline='',encoding='utf-8') as stream:
        table = {row['codepoint']:row['source'] for row in csv.DictReader(stream)}
    for row in rows:
        row['source'] = table.get(row['codepoint'],'source-outline')
    csv_write(args.out/'freetype_all_glyphs.csv',rows)
    report = {'structural':structural,'cmap_size':len(cmap),'raster':raster_summary(rows),
              'codepoint_sources':dict(Counter(row['source'] for row in rows))}
    if features.check_feature('raqm'):
        text = '明朝とゴシック。かな・カナ（123）'
        report['sample_vertical_advance_48px'] = {
            style: ImageFont.truetype(str(path),48).getlength(text,direction='ttb') for style,path in fonts.items()}
        assert len(set(report['sample_vertical_advance_48px'].values()))==1
    for size,stats in report['raster'].items():
        assert stats['all']['square_missing']==stats['all']['round_missing']==0, (size,stats['all'])
    json_write(args.out/'verification.json',report)
    specimen(args.out,fonts)
    corner_detail(args.out,fonts)
    print(report,flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--font',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--jobs',type=int,default=20)
    run(parser.parse_args())
