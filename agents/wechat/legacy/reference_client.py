"""Authenticated Reference Retrieval HTTP client. No database or crawler access."""
from __future__ import annotations
import argparse
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
from urllib import request, error
from urllib.parse import quote, urlencode, urlsplit

DEFAULT_BASE='http://127.0.0.1:18780'
PREFIX='/api/research/wechat'
MAX_RESPONSE_BYTES=4*1024*1024

class ReferenceError(Exception):
    def __init__(self,code,message,*,status=None,retry_after=None,request_id=None):
        super().__init__(message)
        self.code,self.status,self.retry_after,self.request_id=code,status,retry_after,request_id
    def as_dict(self):
        return {'error':{'code':self.code,'message':str(self),'http_status':self.status,
                         'retry_after':self.retry_after,'request_id':self.request_id}}

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):return None

def validate_base(value,allow_remote=False):
    try:
        parsed=urlsplit(value)
        port=parsed.port
        host=parsed.hostname or ''
        if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('','/'):
            raise ValueError()
        local=host=='localhost'
        if not local:
            try:local=ipaddress.ip_address(host).is_loopback
            except ValueError:pass
        if parsed.scheme not in ('http','https') or not host:raise ValueError()
        if not local and (not allow_remote or parsed.scheme!='https'):raise ValueError()
        if port is not None and not 1<=port<=65535:raise ValueError()
    except ValueError:
        raise ReferenceError('CONFIGURATION_ERROR','API 地址必须是本机 HTTP/HTTPS；远端须显式启用且使用 HTTPS，不得包含凭证、查询或路径。') from None
    return value.rstrip('/')

def read_token(environment=None):
    env=os.environ if environment is None else environment
    token=env.get('WI_REFERENCE_API_KEY','').strip()
    if not token and env.get('WI_REFERENCE_TOKEN_FILE'):
        path=Path(env['WI_REFERENCE_TOKEN_FILE'])
        if not path.is_absolute():raise ReferenceError('AUTH_CONFIGURATION','凭证文件必须使用绝对路径。')
        try:
            if path.stat().st_size>8192:raise ValueError()
            token=path.read_text(encoding='utf-8-sig').strip()
            # Support the key issuer's JSON envelope without logging its contents.
            if token.startswith('{'):
                parsed=json.loads(token)
                token=parsed.get('api_key') or parsed.get('token') or parsed.get('key') or ''
        except (OSError,ValueError,TypeError):
            raise ReferenceError('AUTH_CONFIGURATION','无法读取指定的凭证文件。') from None
    if not isinstance(token,str) or not token or len(token)>4096 or any(c.isspace() for c in token):
        raise ReferenceError('AUTH_REQUIRED','请配置 WI_REFERENCE_API_KEY 或 WI_REFERENCE_TOKEN_FILE；不会匿名调用研究资料接口。')
    return token

class ReferenceClient:
    def __init__(self,*,base_url=None,token=None,timeout=35,environment=None):
        env=os.environ if environment is None else environment
        self.base_url=validate_base(base_url or env.get('WI_REFERENCE_API_BASE',DEFAULT_BASE),env.get('WI_REFERENCE_ALLOW_REMOTE')=='1')
        self._token=read_token(env) if token is None else read_token({'WI_REFERENCE_API_KEY':token})
        self.timeout=max(1,min(float(timeout),90))
        self._opener=request.build_opener(request.ProxyHandler({}),NoRedirect())
    def __repr__(self):return f'ReferenceClient(base_url={self.base_url!r}, authenticated=True)'
    def _decode(self,stream):
        raw=stream.read(MAX_RESPONSE_BYTES+1)
        if len(raw)>MAX_RESPONSE_BYTES:raise ReferenceError('RESPONSE_TOO_LARGE','响应超过客户端大小上限；请减少 limit 或按文章读取。')
        try:value=json.loads(raw)
        except (ValueError,UnicodeError):raise ReferenceError('INVALID_RESPONSE','服务返回了非 JSON 响应。') from None
        if not isinstance(value,dict):raise ReferenceError('INVALID_RESPONSE','服务返回结构不是 JSON 对象。')
        return value
    def _request(self,method,suffix,payload=None):
        if not suffix.startswith('/') or suffix.startswith('//') or '\\' in suffix:
            raise ReferenceError('INVALID_PATH','不支持的 API 路径。')
        body=json.dumps(payload,ensure_ascii=False).encode('utf-8') if payload is not None else None
        req=request.Request(self.base_url+PREFIX+suffix,data=body,method=method,headers={
            'Authorization':'Bearer '+self._token,'Accept':'application/json','Content-Type':'application/json',
            'X-Local-Request':'1','User-Agent':'YanXu-Reference-Client/1.0'})
        try:
            with self._opener.open(req,timeout=self.timeout) as response:return self._decode(response)
        except error.HTTPError as exc:
            codes={401:'AUTH_REQUIRED',403:'FORBIDDEN',404:'NOT_FOUND',409:'CONFLICT',422:'INVALID_ARGUMENT',429:'RATE_LIMITED',503:'SERVICE_UNAVAILABLE'}
            try:detail=self._decode(exc)
            except ReferenceError:detail={}
            item=detail.get('error') or detail.get('detail') or {}
            message=item.get('message') or item.get('detail') if isinstance(item,dict) else item
            message=str(message or '研究资料服务拒绝请求；请查看 HTTP 状态和请求编号。').replace(self._token,'[REDACTED]')[:1200]
            retry=exc.headers.get('Retry-After')
            code=item.get('code') if isinstance(item,dict) else None
            raise ReferenceError(code or codes.get(exc.code,'HTTP_ERROR'),message,status=exc.code,
                retry_after=retry,request_id=detail.get('request_id')) from None
        except (error.URLError,socket.timeout,TimeoutError,OSError):
            raise ReferenceError('SERVICE_UNAVAILABLE','无法连接研究资料服务或请求超时；不会自动重复提交检索/刷新任务。') from None
    @staticmethod
    def _identifier(value):
        if not isinstance(value,str) or not value or len(value)>200 or any(ord(c)<32 for c in value):
            raise ReferenceError('INVALID_ARGUMENT','资料/证据/任务 ID 无效。')
        return quote(value,safe='')
    def search(self,query,**options):return self._request('POST','/search',{'query':query,**options})
    def get_article(self,article_id,mode='evidence'):
        if mode not in ('compact','evidence','full'):raise ReferenceError('INVALID_ARGUMENT','无效正文模式。')
        return self._request('GET','/articles/'+self._identifier(article_id)+'?'+urlencode({'mode':mode}))
    def get_evidence(self,evidence_id):return self._request('GET','/evidence/'+self._identifier(evidence_id))
    def topics(self):return self._request('GET','/topics')
    def refresh_topic(self,**options):return self._request('POST','/refresh',options)
    def get_job(self,job_id):return self._request('GET','/jobs/'+self._identifier(job_id))

def main():
    parser=argparse.ArgumentParser(description='研序研究资料 API 客户端（仅 HTTP，不直接读取数据库）')
    sub=parser.add_subparsers(dest='command',required=True)
    search=sub.add_parser('search');search.add_argument('query');search.add_argument('--search-mode',choices=['local','hybrid','refresh'],default='hybrid');search.add_argument('--response-mode',choices=['compact','evidence'],default='compact');search.add_argument('--limit',type=int,default=20)
    article=sub.add_parser('article');article.add_argument('article_id');article.add_argument('--mode',choices=['compact','evidence','full'],default='evidence')
    evidence=sub.add_parser('evidence');evidence.add_argument('evidence_id')
    job=sub.add_parser('job');job.add_argument('job_id')
    sub.add_parser('topics')
    refresh=sub.add_parser('refresh');refresh.add_argument('query')
    args=parser.parse_args()
    try:
        client=ReferenceClient()
        if args.command=='search':result=client.search(args.query,search_mode=args.search_mode,response_mode=args.response_mode,limit=args.limit)
        elif args.command=='article':result=client.get_article(args.article_id,args.mode)
        elif args.command=='evidence':result=client.get_evidence(args.evidence_id)
        elif args.command=='job':result=client.get_job(args.job_id)
        elif args.command=='topics':result=client.topics()
        else:result=client.refresh_topic(query=args.query)
        print(json.dumps(result,ensure_ascii=False));return 0
    except ReferenceError as exc:
        print(json.dumps(exc.as_dict(),ensure_ascii=False));return 1

if __name__=='__main__':raise SystemExit(main())
