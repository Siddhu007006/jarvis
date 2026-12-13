
import hashlib,json,os,zipfile
from pathlib import Path
workspace=Path(os.environ["BP7"])
source=Path(os.environ["BP_ORIGINAL"])
audit=Path(os.environ["BP6"])
v2=source.parent.parent/'BlackPrince_UL234_V2_Motion_Preview.blend'
archive=source.parent.parent/(source.parent.name+".zip")
paths={'original_preview':(source,'43CD75A3188235E2FDF422308CD66193EB879E5D3392CC1266B0484846790201'),
       'v2':(v2,'96B15E680C0187FC2F8082A83B7402148E8B75B0BC95E4568718888F151AC759'),
       'bp6_audit':(audit/'visual_audit.json','779B7B7C4CA458CDEE1729EC3C4004E72E971D563730C6569B952B38BA627314')}
def file_sha(path):
 with path.open("rb") as f: return hashlib.file_digest(f,'sha256').hexdigest().upper()
data={}
for k,(p,expected) in paths.items():
 found=file_sha(p)
 data[k]={'path':str(p),'before':expected,'after':found,'unchanged':found==expected}
with zipfile.ZipFile(archive) as zip:
 name=f"{source.parent.name}/{source.name}"
 with zip.open(name) as f: zipped=hashlib.file_digest(f,'sha256').hexdigest().upper()
data['archive_original']={'path':str(archive),'member':name,'sha256':zipped,
                          'matches_original':zipped==data['original_preview']['after']}
(workspace/'source_integrity.json').write_text(json.dumps(data,indent=2))
assert all(d.get('unchanged',d.get('matches_original')) for d in data.values())
print("Source, V2, BP6 SHA-256 and ZIP original: verified")

