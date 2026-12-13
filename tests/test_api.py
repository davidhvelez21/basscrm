"""Pruebas de integración HTTP reales para BassCRM. Ejecutar: py -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import json
import threading
import unittest
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, Request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
TEMP = tempfile.TemporaryDirectory()
os.environ['BASSCRM_DATA_DIR'] = TEMP.name
import server

class BassCRMApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd=server.serve('127.0.0.1',0)
        cls.port=cls.httpd.server_address[1]
        cls.thread=threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown();cls.httpd.server_close();cls.thread.join()
        TEMP.cleanup()

    def client(self):
        return {'opener':build_opener(HTTPCookieProcessor(CookieJar())),'csrf':None}

    def req(self,c,path,method='GET',data=None):
        payload=json.dumps(data).encode('utf-8') if data is not None else None
        headers={}
        if payload is not None:headers['Content-Type']='application/json'
        if method not in ('GET','HEAD') and c['csrf']:headers['X-CSRF-Token']=c['csrf']
        url=f'http://127.0.0.1:{self.port}'+path
        req=Request(url,data=payload,headers=headers,method=method)
        try:
            res=c['opener'].open(req);status=res.status;result=json.loads(res.read().decode('utf-8'))
        except HTTPError as e:
            status=e.code;result=json.loads(e.read().decode('utf-8'))
        if result.get('csrf'):c['csrf']=result['csrf']
        return status,result

    def login(self,username,password):
        c=self.client()
        self.assertEqual(self.req(c,'/api/session')[0],200)
        status,data=self.req(c,'/api/login','POST',{'username':username,'password':password})
        self.assertEqual(status,200,data)
        return c,data['user']

    def test_workflow(self):
        admin,au=self.login('david','1234')
        self.assertEqual(au['role'],'admin')
        self.assertEqual(au['must_change_password'],1)
        bad={'username':'ana','password':'short'}
        self.assertEqual(self.req(admin,'/api/users','POST',bad)[0],400)
        self.assertEqual(self.req(admin,'/api/users','POST',{'username':'ana','full_name':'Ana Pérez','email':'ana@example.com','password':'ClaveFuerte25','role':'agent'})[0],201)
        self.assertEqual(self.req(admin,'/api/users','POST',{'username':'luis','full_name':'Luis López','password':'ClaveFuerte26','role':'agent'})[0],201)
        status,people=self.req(admin,'/api/users')
        self.assertEqual(status,200)
        ana=next(u['id'] for u in people['users'] if u['username']=='ana')
        luis=next(u['id'] for u in people['users'] if u['username']=='luis')
        status,data=self.req(admin,'/api/clients','POST',{'full_name':'Cliente de prueba','phone':'555001','email':'test@example.com','country':'Colombia','status':'No Answer 4','assigned_to':ana})
        self.assertEqual(status,201,data)
        cid=data['id']
        self.assertEqual(self.req(admin,f'/api/clients/{cid}/comments','POST',{'body':'Nota pública','is_private':False})[0],201)
        self.assertEqual(self.req(admin,f'/api/clients/{cid}/comments','POST',{'body':'Nota personal de David','is_private':True})[0],201)
        ana_client,_=self.login('ana','ClaveFuerte25')
        luis_client,_=self.login('luis','ClaveFuerte26')
        status,data=self.req(ana_client,'/api/clients')
        self.assertEqual(status,200)
        self.assertTrue(any(c['id']==cid for c in data['clients']))
        status,data=self.req(luis_client,'/api/clients')
        self.assertEqual(status,200);self.assertEqual(data['total'],0)
        self.assertEqual(self.req(luis_client,f'/api/clients/{cid}')[0],403)
        self.assertEqual(self.req(ana_client,f'/api/clients/{cid}', 'PATCH',{'assigned_to':luis})[0],403)
        status,data=self.req(ana_client,f'/api/clients/{cid}')
        self.assertEqual(status,200)
        self.assertEqual(len(data['comments']),1)
        self.assertEqual(data['comments'][0]['body'],'Nota pública')
        self.assertEqual(self.req(ana_client,f'/api/clients/{cid}/comments','POST',{'body':'Mi comentario personal','is_private':True})[0],201)
        status,data=self.req(ana_client,f'/api/clients/{cid}')
        self.assertEqual(len(data['comments']),2)
        self.assertEqual(self.req(ana_client,f'/api/clients/{cid}','PATCH',{'status':'Call Back'})[0],200)
        self.assertEqual(self.req(admin,f'/api/clients/{cid}/appointments','POST',{'title':'Llamada comercial','starts_at':'2030-03-01T12:00:00+00:00','user_id':ana})[0],201)
        status,data=self.req(ana_client,'/api/appointments')
        self.assertEqual(status,200);self.assertEqual(len(data['appointments']),1)
        apid=data['appointments'][0]['id']
        self.assertEqual(self.req(ana_client,f'/api/appointments/{apid}','PATCH',{'status':'completed'})[0],200)
        self.assertEqual(self.req(luis_client,f'/api/appointments/{apid}','PATCH',{'status':'cancelled'})[0],403)
        self.assertEqual(self.req(admin,f'/api/clients/{cid}','PATCH',{'assigned_to':luis})[0],200)
        self.assertEqual(self.req(ana_client,f'/api/clients/{cid}')[0],403)
        self.assertEqual(self.req(luis_client,f'/api/clients/{cid}')[0],200)
        self.assertEqual(self.req(admin,'/api/import','POST',{'csv':'nombre,telefono,correo,pais,estado,asignado\nCliente CSV,11123,csv@example.com,México,Potencial,ana'})[0],200)
        self.assertEqual(self.req(admin,'/api/clients?status=Potencial')[1]['total'],1)
        self.assertEqual(self.req(ana_client,'/api/export')[0],403)
        self.assertEqual(self.req(admin,'/api/me/password','POST',{'current_password':'1234','new_password':'StrongPassword2026'})[0],200)
        status,data=self.req(admin,'/api/me')
        self.assertEqual(data['user']['must_change_password'],0)
        self.assertEqual(self.req(luis_client,'/api/users','POST',{'username':'evil','password':'password123'})[0],403)
        self.assertEqual(self.req(admin,f'/api/clients/{cid}','DELETE',{})[0],200)
        self.assertEqual(self.req(luis_client,f'/api/clients/{cid}')[0],404)

    def test_csrf_and_login_security(self):
        c=self.client()
        status,res=self.req(c,'/api/login','POST',{'username':'david','password':'1234'})
        self.assertEqual(status,403)
        self.assertEqual(self.req(c,'/api/session')[0],200)
        self.assertEqual(self.req(c,'/api/login','POST',{'username':'david','password':'wrong'})[0],401)
        self.assertEqual(self.req(c,'/api/clients')[0],401)

if __name__=='__main__':unittest.main()
