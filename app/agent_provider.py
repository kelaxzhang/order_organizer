"""Model adapters; credentials use Windows DPAPI or the macOS login Keychain."""
from __future__ import annotations
import ctypes,json,os,pathlib,re,sys,urllib.request,urllib.error,urllib.parse

PRESETS={
 'deepseek':{'label':'DeepSeek','base_url':'https://api.deepseek.com','model':'deepseek-flash','protocol':'chat'},
 'openai':{'label':'OpenAI','base_url':'https://api.openai.com/v1','model':'gpt-6.2-astra','protocol':'responses'},
 'anthropic':{'label':'Claude','base_url':'https://api.anthropic.com/v1','model':'claude-sonnet-4-6','protocol':'anthropic'},
 'gemini':{'label':'Gemini','base_url':'https://generativelanguage.googleapis.com/v1beta/openai','model':'gemini-4-hydrogen','protocol':'chat'},
 'custom':{'label':'其他兼容服务','base_url':'','model':'','protocol':'chat'},
}

class Blob(ctypes.Structure):
 _fields_=[('size',ctypes.c_uint32),('data',ctypes.POINTER(ctypes.c_ubyte))]

def crypt(data,protect=True):
 if os.name!='nt':raise ValueError('此版本使用 Windows 账户加密保存密钥，请在 Windows 中设置。')
 buf=ctypes.create_string_buffer(data);source=Blob(len(data),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)));dest=Blob()
 fn=ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
 if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(dest)):raise ValueError('本机密钥加密或解密失败，请重新填写。')
 try:return ctypes.string_at(dest.data,dest.size)
 finally:ctypes.windll.kernel32.LocalFree(dest.data)

def has_key(store):
 if sys.platform=='darwin':
  import mac_keychain
  return mac_keychain.has(store.data)
 return (store.data/'assistant-key.bin').exists()

def settings(store,private=False):
 p=store.data/'assistant-settings.json'
 cfg=json.loads(p.read_text(encoding='utf-8')) if p.exists() else dict(provider='deepseek',**PRESETS['deepseek'],auto_check=True)
 secret=store.data/'assistant-key.bin';cfg['has_key']=has_key(store)
 if private and cfg['has_key']:
  if sys.platform=='darwin':
   import mac_keychain
   cfg['api_key']=mac_keychain.read(store.data)
  else:cfg['api_key']=crypt(secret.read_bytes(),False).decode()
 cfg['presets']=PRESETS
 return cfg

def validate_endpoint(url):
 u=urllib.parse.urlsplit(str(url).strip())
 if u.scheme!='https' and not (u.scheme=='http' and u.hostname in ['localhost','127.0.0.1','::1']):raise ValueError('接口地址须使用 HTTPS；本机模型可用 localhost 或 127.0.0.1。')
 if not u.hostname or u.username or u.password or u.query or u.fragment:raise ValueError('请填写不含账号、参数或密钥的接口基础地址。')
 return str(url).strip().rstrip('/')

def save_settings(store,data):
 provider=data.get('provider','deepseek')
 if provider not in PRESETS:raise ValueError('请选择模型服务')
 preset=PRESETS[provider];old=settings(store)
 base=validate_endpoint(data.get('base_url') or preset['base_url']);model=str(data.get('model') or preset['model']).strip()
 if not model or len(model)>160:raise ValueError('请填写模型名称')
 protocol=data.get('protocol') or preset['protocol']
 if protocol not in ['chat','responses','anthropic']:raise ValueError('不支持的接口格式')
 cfg=dict(provider=provider,base_url=base,model=model,protocol=protocol,auto_check=bool(data.get('auto_check',True)))
 key=str(data.get('api_key') or '').strip();secret=store.data/'assistant-key.bin'
 # A saved key is never silently sent to a newly selected host.
 if not key and (base!=old.get('base_url') or provider!=old.get('provider')) and has_key(store):raise ValueError('更换服务后请重新填写该服务的 API Key。')
 if key:
  if len(key)>8192 or any(c in key for c in '\r\n'):raise ValueError('API Key 格式不正确')
  if sys.platform=='darwin':
   import mac_keychain
   mac_keychain.write(store.data,key)
  else:
   tmp=secret.with_suffix('.tmp');tmp.write_bytes(crypt(key.encode()));os.replace(tmp,secret)
 p=store.data/'assistant-settings.json';tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,p)
 return settings(store)

def forget_key(store):
 if sys.platform=='darwin':
  import mac_keychain
  mac_keychain.delete(store.data)
 else:(store.data/'assistant-key.bin').unlink(missing_ok=True)
 return settings(store)

class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kwargs):return None

class ModelClient:
 def __init__(self,config):self.config=config
 def complete(self,messages):
  c=self.config;key=c.get('api_key')
  if not key:raise ValueError('请先在助手设置中保存 API Key。')
  base=validate_endpoint(c['base_url']);protocol=c['protocol'];headers={'Content-Type':'application/json','Accept':'application/json','User-Agent':'CFID-Workbench/1.1'}
  if protocol=='anthropic':
   path='/messages';headers.update({'x-api-key':key,'anthropic-version':'2023-06-01'})
   body={'model':c['model'],'max_tokens':3200,'system':'\n'.join(m['content'] for m in messages if m['role']=='system'),'messages':[m for m in messages if m['role']!='system']}
  elif protocol=='responses':
   path='/responses';headers['Authorization']='Bearer '+key;body={'model':c['model'],'input':messages,'max_output_tokens':5000,'store':False}
  else:
   path='/chat/completions';headers['Authorization']='Bearer '+key;body={'model':c['model'],'messages':messages,'max_tokens':3600,'stream':False}
   if c.get('provider')=='deepseek':
    # Leave enough room for the provider's default thinking mode and final action.
    body.update(max_tokens=8192,reasoning_effort='low')
    if any(m['role']=='system' and 'JSON' in m['content'] for m in messages):body['response_format']={'type':'json_object'}
  url=base if base.endswith(path) else base+path
  for attempt in range(2):
   value=self.request(url,body,headers)
   try:
    if protocol=='anthropic':text='\n'.join(x['text'] for x in value['content'] if x.get('type')=='text')
    elif protocol=='responses':text='\n'.join(x['text'] for o in value.get('output',[]) for x in o.get('content',[]) if x.get('type')=='output_text')
    else:text=value['choices'][0]['message'].get('content') or ''
    if not isinstance(text,str) or not text.strip():raise ValueError()
    if protocol=='chat' and value['choices'][0].get('finish_reason')=='length':raise ValueError()
    return text
   except (KeyError,IndexError,TypeError,ValueError):
    if attempt==0 and c.get('provider')=='deepseek' and protocol=='chat':
     # JSON mode can replace non-JSON output with spaces. Retry once without
     # that filter; the action parser and evidence checks still apply.
     body.pop('response_format',None);body['max_tokens']=12288
     body['messages']=messages+[{'role':'user','content':'上一回复为空或不完整。请直接给出完整答复；如要求JSON，只输出一个完整JSON对象，不加说明或代码块。'}]
     continue
    raise ValueError('模型未返回完整可用答复，已重试；本单未修改，可稍后继续核对。') from None

 def request(self,url,body,headers):
  req=urllib.request.Request(url,json.dumps(body,ensure_ascii=False).encode(),headers,method='POST')
  try:
   with urllib.request.build_opener(NoRedirect()).open(req,timeout=55) as r:
    raw=r.read(4_000_001)
    if len(raw)>4_000_000:raise ValueError('模型回复过长，请缩小核对范围。')
    value=json.loads(raw)
  except urllib.error.HTTPError as e:
   # Provider bodies can echo requests or keys: do not log or forward them.
   msg={401:'API Key 无效或已失效',403:'此密钥无权访问所选模型',404:'接口地址或模型名不存在',429:'模型服务限流或额度不足',400:'模型不接受当前请求，请检查模型名与接口格式',402:'模型账户额度不足'}.get(e.code,'模型服务暂时不可用')
   raise ValueError(f'{msg}（HTTP {e.code}）。') from None
  except (OSError,TimeoutError,urllib.error.URLError):raise ValueError('无法连接模型服务或请求超时，请检查网络和接口地址。') from None
  except (ValueError,KeyError):raise ValueError('模型服务返回了无法识别的响应。') from None
  return value

def json_reply(text):
 text=re.sub(r'^```(?:json)?\s*|\s*```$','',text.strip(),flags=re.I)
 try:v=json.loads(text)
 except ValueError:
  a=text.find('{');b=text.rfind('}')
  if a<0 or b<a:raise ValueError('模型未按约定返回结果') from None
  try:v=json.loads(text[a:b+1])
  except ValueError:raise ValueError('模型未按约定返回结果') from None
 if not isinstance(v,dict):raise ValueError('模型结果应为一个对象')
 return v
