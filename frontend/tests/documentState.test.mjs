import test from 'node:test'
import assert from 'node:assert/strict'
import { documentActions, versionLabel, parsePrintedPages, errorMessage } from '../src/utils/documentState.js'
const draft={status:'active',source_kind:'upload',is_current:0,review_status:'pending_review',processing_status:'pending',chunk_count:2}
test('draft permits parse, edit and review, not publish',()=>{const a=documentActions(draft);assert.ok(a.process&&a.edit&&a.accept&&a.reject);assert.equal(a.publish,false)})
test('accepted unpublished permits publication and correction',()=>{const a=documentActions({...draft,review_status:'accepted'});assert.ok(a.publish&&a.edit&&a.reject);assert.equal(a.process,false)})
test('published is read-only but can be deleted',()=>{const d={...draft,is_current:1,published_at:'now',processing_status:'indexed',review_status:'accepted'};const a=documentActions(d);assert.equal(versionLabel(d)[0],'当前有效');assert.ok(a.delete);assert.ok(!a.edit&&!a.publish&&!a.process)})
test('historical can be explicitly activated',()=>{const d={...draft,published_at:'then',review_status:'accepted'};assert.equal(versionLabel(d)[0],'历史版本');assert.ok(documentActions(d).publish);assert.ok(!documentActions(d).edit)})
test('deleted permits restore and cleanup, not publish',()=>{const a=documentActions({...draft,status:'deleted',cleanup_pending_count:2});assert.ok(a.restore&&a.cleanup);assert.ok(!a.publish&&!a.edit&&!a.delete)})
test('printed pages are positive distinct integers, no assumed PDF offset',()=>{assert.deepEqual(parsePrintedPages('13, 12，13'),[12,13]);assert.deepEqual(parsePrintedPages(''),[]);for(const s of ['0','-1','12-13','a','1.5']) assert.throws(()=>parsePrintedPages(s))})
test('duplicate detail message is readable',()=>assert.equal(errorMessage({response:{data:{detail:{message:'重复',suggestion:'查看已有记录'}}}}),'重复 查看已有记录'))
test('timeout offers refresh instead of automatic retry',()=>assert.match(errorMessage({code:'ECONNABORTED'}),/刷新/))
