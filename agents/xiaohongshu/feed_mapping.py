"""Map public page note data; never infer dates from IDs or fetch media."""
import datetime
NATIVE_DETAIL_JS=r'''(()=>{const id=location.pathname.match(/(?:explore|search_result)\/([a-f0-9]{24})/)?.[1]||location.pathname.match(/\/([a-f0-9]{24})$/)?.[1];const n=window.__INITIAL_STATE__?.note?.noteDetailMap?.[id]?.note;if(!n||n.noteId!==id)return null;return {noteId:n.noteId,title:n.title,desc:n.desc,time:n.time,type:n.type,user:n.user,image_count:n.imageList?.length||0,subtitles_available:!!n.video?.subtitles}})()'''
def augment(payload,native):
 if not native or native.get('noteId')!=payload.get('note_id'):return []
 payload['available_metadata']={'note_type':native.get('type'),'image_count':native.get('image_count',0),'subtitles_available':bool(native.get('subtitles_available')),'locator':'public_page.note.noteDetailMap[requested_id].note'}
 payload['material_status']='MEDIA_UNPROCESSED' if native.get('image_count') or native.get('type')=='video' else 'TEXT_DESCRIPTION_ONLY'
 if not payload.get('body') and isinstance(native.get('desc'),str):payload['body']=native['desc'];payload['body_locator']='public_page.note.desc'
 raw=native.get('time')
 if isinstance(raw,(int,float)) and not isinstance(raw,bool) and 1262304000000<=raw<=datetime.datetime.now(datetime.timezone.utc).timestamp()*1000+86400000:
  value=datetime.datetime.fromtimestamp(raw/1000,datetime.timezone.utc).isoformat()
  return [{'locator':'public_page.note.time','value':value,'label':'published'}]
 return []
