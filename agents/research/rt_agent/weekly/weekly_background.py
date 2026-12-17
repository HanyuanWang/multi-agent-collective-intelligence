"""Evidence-backed academic affiliations, not nationality or ethnicity inference."""
import re,unicodedata
from urllib.parse import urlsplit
# Bounded, extendable routing dictionary. Each location has an original source.
# Attendance/employment still requires the author's own A/B observation.
INSTITUTIONS=[
 ('Tsinghua University',['清华大学'],'中国内地','https://www.tsinghua.edu.cn/en/Contact.htm'),
 ('Chongqing University',['重庆大学'],'中国内地','https://personal.ntu.edu.sg/boan/'),
 ('Shanghai Jiao Tong University',['SJTU','上海交通大学','Shanghai Jiao Tong University (SJTU)'],'中国内地','https://en.sjtu.edu.cn/about-us'),
 ('Zhejiang University',['浙江大学'],'中国内地','https://www.zju.edu.cn/english/about/main.htm'),
 ('Wuhan University of Science and Technology',['WUST','武汉科技大学'],'中国内地','https://en.wust.edu.cn/About1/Overview.htm'),
 ('Sun Yat-sen University',['中山大学'],'中国内地','https://lingnan.sysu.edu.cn/mba/en/About/SYSU'),
 ('South China Agricultural University',['华南农业大学'],'中国内地','https://english.scau.edu.cn/412/main.psp'),
 ('University of Electronic Science and Technology of China',['UESTC','电子科技大学'],'中国内地','https://en.uestc.edu.cn/UESTC_Brochure.pdf'),
 ('Peking University',['北京大学','PKU'],'中国内地','https://english.pku.edu.cn/collaboration.html'),
 ('Hong Kong University of Science and Technology',['HKUST','香港科技大学','香港科技大學','Hong Kong University of Science and Technology (HKUST)'],'中国香港','https://hkust.edu.hk/visit')]

def normalized(value):
    s=unicodedata.normalize('NFKC',str(value or '')).strip().casefold()
    s=re.sub(r'^the\s+','',s)
    return re.sub(r'\s+',' ',s)

INDEX={normalized(alias):{'name':name,'academic_region':region,'source_url':url}
 for name,aliases,region,url in INSTITUTIONS for alias in [name,*aliases]}

def background_from_observation(obs):
    if obs.get('source_type') not in {'A','B'} or obs.get('verification_status') not in {'verified','reviewed_existing','source_supported'}:return None
    url=obs.get('source_url') or ''
    try:
        u=urlsplit(url)
        if u.scheme not in {'http','https'} or not u.hostname or u.username:return None
    except ValueError:return None
    value=obs.get('field_value');field=obs.get('field_name','')
    if not isinstance(value,dict):return None
    rules={'中国教育经历':'china_education','公开中国教育经历':'china_education','中国任职经历':'china_employment','公开中国任职经历':'china_employment'}
    basis=rules.get(value.get('basis')) if field=='collection.eligibility' else None
    institution=None
    if basis is None:
        institution=INDEX.get(normalized(value.get('institution') or value.get('name')))
        if not institution:return None
        if field.startswith('education.') and value.get('degree'):basis='china_education'
        elif field.startswith('employment.') and (value.get('role') or value.get('role_title')):basis='china_employment'
        else:return None
    result={'basis':basis,'url':url,'status':'source_supported','observation_id':obs.get('observation_id'),
      'field_name':field,'institution':value.get('institution') or value.get('name'),
      'rule':'sourced_academic_background_v2','academic_background_only':True}
    if institution:result.update(institution_name=institution['name'],academic_region=institution['academic_region'],institution_location_source_url=institution['source_url'])
    return result
