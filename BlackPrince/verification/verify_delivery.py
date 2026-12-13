import collections
import hashlib
import json
import zipfile
from pathlib import Path

r=Path('BlackPrince')
v=r/'verification'
h=v/'historical'/'BP8'
read=lambda p:json.loads(p.read_text(encoding='utf-8'))
def sha(p):
    with p.open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
def write(p,data):
    if p.name == 'phases.json' and p.exists():
        assert read(p) == data, 'Phase registry changed after the consolidation snapshot'
        return
    p.write_text(json.dumps(data,indent=2),encoding='utf-8')
sources=read(r/'backups'/'source_manifest.json')
for record in sources['sources']:
    assert sha(Path(record['original']))==sha(r/record['backup'])==record['sha256'],record['name']
for rec in sources['original_texture_recovery']:
    assert sha(r/rec['backup'])==rec['sha256'],rec['name']
bp8=Path('BP8_20261207T083525389Z')
historical_files=[p for p in h.rglob('*') if p.is_file()]
for p in historical_files:
    assert sha(p)==sha(bp8/p.relative_to(h)),p
lab=r/'BlackPrince_MovementLab.blend'
master=r/'BlackPrince_Master.blend'
assert {x.name for x in r.glob('*.blend')}=={lab.name,master.name}
reg=read(v/'consolidation_regression.json')
assert reg['status']=='PASS' and reg['r6_frames']==337 and not any(reg['mesh_and_pose_mismatch_frames'].values())
binding=read(r/'movement_lab'/'binding.json')
assert binding['master']==sha(master)==reg['master_sha256']
assert binding['lab']==sha(lab)==reg['lab_sha256']==read(h/'automated_qualification.json')['asset_sha256']
lab_frames=reg['bp8_reopen']
assert lab_frames['frames']==11593 and lab_frames['clips']==294
stage=read(v/'stage_regression.json')
assert stage['matches_previous_character'] and stage['pose_and_mesh_frames_matched_to_candidate']==337
assert stage['bp8_channel_replay']==lab_frames
assert stage['automated_anatomical_and_owner_qualification']=='NOT TESTED'
d=read(v/'BlackPrince_hands_test_2.inventory.json')
maps=d['vrm']['humanoid_vrm1']
finger={k:n for k,n in maps.items() if any(word in k for word in ('Thumb','Index','Middle','Ring','Little'))}
assert len(finger)==30 and len(set(finger.values()))==30 and all(d['meshes']['body']['weight_counts'][b]>0 for b in finger.values())
assert len(d['bones'])==166
assert sum(x.startswith('BP7_R6_') for x in d['meshes']['body']['morphs'])==8
region_spec=read(r/'movement_lab'/'regions.json')
for x in region_spec:
    b=x['bone']
    assert all(n in d['bones'] for n in (b if isinstance(b,list) else [b]))
caps=read(r/'capabilities'/'body_regions.json')
assert {x['region'] for x in caps['regions']}=={x['key'] for x in region_spec}-{ 'whole_body' }
current=v/'owner'
manual=read(current/'manual_verification.json')['results']
matrix=read(current/'readiness_matrix.json')
counts=collections.Counter(x['automated'] for x in matrix)
assert counts=={'PASS':10,'FAIL':253,'APPROXIMATED':29,'UNSUPPORTED':2}
assert len(manual)==len(matrix)==294 and all(x['verdict']=='NOT TESTED' for x in manual.values())
assert not any(x['qualified'] for x in matrix)
for row in matrix:
    assert (current/row['endpoint_image']).is_file(),row['id']
    witness=row['witness_images']
    for ref in witness.values() if isinstance(witness,dict) else witness:
        assert (current/ref).is_file(),ref
    exact=row['exact_geometry_witness']
    if exact and exact.get('local_render'):
        assert (current/exact['local_render']).is_file(),exact['local_render']
paths=list(r.rglob('*.py'))
for p in paths: compile(p.read_bytes(),str(p),'exec')
package=r/'movement_lab'/'BlackPrince_MovementLab.zip'
with zipfile.ZipFile(package) as zip:
    assert zip.testzip() is None
    assert set(zip.namelist())=={'black_prince_movement_lab/'+n+'.py' for n in ('__init__','catalog','motion')}
    assert all(zip.read(n)==(r/'movement_lab'/n).read_bytes() for n in zip.namelist())

native=read(v/'movement_lab_native_smoke.json')
assert native['success'] and not native['background'] and all(native['checks'].values()) and native['model_file_unchanged']
assert native['checks']['selection_does_not_copy_prior_review'] and native['checks']['selection_restores_own_review']

result={'status':'PASS','source_and_backup_hashes':len(sources['sources']),'backed_up_textures':len(sources['original_texture_recovery']),'historical_evidence_files_hash_verified':len(historical_files),'audited_finger_mappings':len(finger),'python_sources_compiled':len(paths),'native_checks':len(native['checks']),'active_blend_names':[master.name,lab.name]}
write(v/'delivery_checks.json',result)
write(r/'capabilities'/'phases.json',{
  'schema':1,'protocol':'DEVELOPMENT.md','baseline':{'version':'Consolidation 1 / R6 character','master_sha256':reg['master_sha256'],'lab_sha256':reg['lab_sha256'],'shared_character_fingerprint':binding['character']},
  'phases':[
    {'id':'bp7-r6','body_region_scope':['upper_limbs'],'implementation_status':'PRESERVED',
     'automated_verification_status':'337-frame playback regression PASS','owner_verification_status':'HISTORICALLY ACCEPTED FOR AUTHORED MOTIONS',
     'known_defects':[],'accepted_limitations':['R6 approval covers its authored sequence'],
     'baseline_version':'BP7 R6','baseline_sha256':reg['source_sha256'],'approval_status':'HISTORICALLY APPROVED','regression_verification_status':'PASS'},
    {'id':'bp8','body_region_scope':['upper_limbs'],'implementation_status':'DIAGNOSTICS PRESERVED',
     'automated_verification_status':dict(counts),'owner_verification_status':'NOT TESTED',
     'known_defects':['253 whole-pose failures','29 approximation cases','2 unsupported palm cupping cases'],
     'accepted_limitations':[],'baseline_version':'BP8 test file','baseline_sha256':reg['lab_sha256'],
     'approval_status':'PENDING','regression_verification_status':'11,593 saved frames replayed'},
    {'id':'consolidation-1','body_region_scope':['whole_character_inventory','upper_limbs_preservation','movement_lab'],
     'implementation_status':'READY FOR OWNER REVIEW','automated_verification_status':'PASS','owner_verification_status':'NOT TESTED',
     'known_defects':['Four legacy modifier animation paths were already inert in R6','Legacy original has two unresolved external references','BP8 technical failures preserved'],
     'accepted_limitations':[],'baseline_version':'Consolidation 1 / R6 character','baseline_sha256':reg['master_sha256'],
     'approval_status':'PENDING','regression_verification_status':'PASS',
     'evidence':['verification/consolidation_regression.json','verification/movement_lab_native_smoke.json','verification/delivery_checks.json','verification/stage_regression.json']},
    {'id':'head-neck','body_region_scope':['head_neck'],'implementation_status':'NOT STARTED','automated_verification_status':'NOT TESTED',
     'owner_verification_status':'NOT TESTED','known_defects':[],'accepted_limitations':[],
     'baseline_version':'Consolidation 1 / R6 character','baseline_sha256':reg['master_sha256'],
     'approval_status':'BLOCKED PENDING CONSOLIDATION APPROVAL','regression_verification_status':'NOT TESTED'}]})
print(json.dumps(result))