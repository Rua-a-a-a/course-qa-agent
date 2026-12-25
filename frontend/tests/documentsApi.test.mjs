import test from 'node:test'
import assert from 'node:assert/strict'
import api from '../src/api/client.js'
import * as docs from '../src/api/documents.js'

test('upload sends raw file and encoded metadata, not multipart or JSON', async () => {
  globalThis.window={localStorage:{getItem:()=> 'test-token'}}
  const calls=[]
  const old=api.defaults.adapter
  api.defaults.adapter=async config=>{
    calls.push(config)
    return {data:{ok:true},status:200,statusText:'OK',headers:{},config}
  }
  try {
    const file=new File(['测试'], '教材 第4章.txt', {type:'text/plain'})
    await docs.uploadDocument(file,'软件工程补充')
    assert.equal(calls[0].url,'/admin/documents/upload')
    assert.equal(calls[0].data,file)
    assert.equal(calls[0].headers.get('X-Filename'),encodeURIComponent(file.name))
    assert.equal(calls[0].headers.get('Content-Type'),'application/octet-stream')
    assert.equal(calls[0].headers.get('Authorization'),'Bearer test-token')
    await docs.listDocuments(20,40,false)
    assert.deepEqual(calls[1].params,{limit:20,offset:40,include_deleted:false})
    await docs.editChunk('doc 1','chunk/2',{printed_pages:[4]})
    assert.equal(calls[2].url,'/admin/documents/doc%201/chunks/chunk%2F2')
    assert.deepEqual(JSON.parse(calls[2].data),{printed_pages:[4]})
    await docs.reviewDocument('d','accept')
    await docs.publishDocument('d')
    await docs.deleteDocument('d')
    await docs.restoreDocument('d')
    await docs.retryCleanup('d')
    assert.deepEqual(calls.slice(3).map(x=>[x.method,x.url]),[
      ['post','/admin/documents/d/review'],['post','/admin/documents/d/publish'],
      ['delete','/admin/documents/d'],['post','/admin/documents/d/restore'],
      ['post','/admin/documents/d/retry-cleanup']])
  } finally {api.defaults.adapter=old;delete globalThis.window}
})
