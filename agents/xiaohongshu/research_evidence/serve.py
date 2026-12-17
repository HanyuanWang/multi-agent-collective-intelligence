import service
import uvicorn
if __name__=='__main__':uvicorn.run('http_api:app',host='127.0.0.1',port=18788,access_log=False)
