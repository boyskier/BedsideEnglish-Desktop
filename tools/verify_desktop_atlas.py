"""Check embedded native geometry against preserved, source-verified JVM samples."""
from pathlib import Path
import hashlib
import json
import math
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from app.analysis.pe_atlas import load_cards
from app.ui.pe_atlas_renderer import AtlasRenderer,asset_path


def main():
    baseline=ROOT/'tests/golden/android-20261026'
    evidence=json.loads((baseline/'atlas-native-evidence.json').read_text(encoding='utf-8'))
    sample_file=baseline/'atlas-jvm-samples.json'
    assert hashlib.sha256(sample_file.read_bytes()).hexdigest()==evidence['samples_sha256']
    android=ROOT.parent/'Medvoicetrainer-android-app-version/app/src/main/java/com/example/medvoicetrainer/analysis'
    for name,digest in evidence['shared_sources'].items():
        assert hashlib.sha256((android/name).read_bytes()).hexdigest()==digest,name
    provenance=json.loads(asset_path('provenance.json').read_text(encoding='utf-8'))
    assert hashlib.sha256(asset_path('renderer.js').read_bytes()).hexdigest()==provenance['rendererSha256']
    cards={c['id']:c for c in load_cards()}
    samples=json.loads(sample_file.read_text(encoding='utf-8'))
    renderer=AtlasRenderer()
    failures=[]
    topology=0
    bounds=0
    try:
        for s in samples:
            args=[json.dumps(cards[s['id']],ensure_ascii=False),s['p'],s['lang'],s['elevation'],s['azimuth'],s['diagram']]
            actual=json.loads(renderer._js.eval('PeAtlasNative.atlasSummary(...'+json.dumps(args)+')'))
            if s['summary'][:6]!=actual[:6]:
                topology+=1
            for i,(expected,value) in enumerate(zip(s['summary'],actual)):
                if i<5:limit=2
                elif i==5:limit=16
                elif i==7:limit=0
                elif 9<=i<=12:
                    limit=.15
                    bounds=max(bounds,abs(expected-value))
                elif i==6:limit=max(1,abs(expected)*.0005)
                else:limit=max(.05,abs(expected)*.005)
                if not math.isfinite(value) or abs(expected-value)>limit:
                    failures.append([s['id'],s['p'],s['lang'],s['diagram'],i,expected,value])
            assert len(actual)==len(s['summary'])
        # Exercise the actual Pillow painter for both diagram and mannequin,
        # bilingual labels, and cards from every authored renderer family.
        from PIL import Image,ImageDraw
        selected=[next(c for c in cards.values() if c.get('diagram',{}).get('region')==region)
                  for region in ['lower_limb_sensory','otoscopy_exam','epley_detail','abi_exam','rectal_clinical','speculum_clinical']]
        sheet=Image.new('RGB',(960,3*300),'white')
        for i,card in enumerate(selected):
            image=renderer.image(card,0,'ko',diagram=True,width=480)
            assert image.getextrema()[0][0]!=image.getextrema()[0][1]
            x,y=(i%2)*480,(i//2)*300
            sheet.paste(image,(x,y))
        output=ROOT/'tests/results/desktop-atlas'
        output.mkdir(parents=True,exist_ok=True)
        sheet.save(output/'contact-sheet.png')
        report={'cards':len(cards),'samples':len(samples),'topology_difference_samples':topology,
                'max_bounds_error_px_at_480':bounds,'failures':failures}
        (output/'validation.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report))
        assert not failures
    finally:
        renderer.close()


if __name__=='__main__':
    main()
