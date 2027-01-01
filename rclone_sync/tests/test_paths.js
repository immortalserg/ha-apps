'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const paths=require('../web/paths.js');
test('selected nested cloud folders retain their path under a local or cloud destination',()=>{
 const relative=paths.relative('google:Documents/Taxes','google:');
 assert.equal(relative,'Documents/Taxes');
 assert.equal(paths.join('/share/Google Drive',relative),'/share/Google Drive/Documents/Taxes');
 assert.equal(paths.join('backup:',relative),'backup:Documents/Taxes');
 assert.equal(paths.join('backup:folder:',relative),'backup:folder:/Documents/Taxes');
});
test('local source tree retains its relative path and rejects non-descendants',()=>{
 assert.equal(paths.relative('/share/source/a','/share'),'source/a');
 for(const bad of ['/share','/share2/a','/share/a/../b','/share/a//b','/share/a/./b']) assert.throws(()=>paths.relative(bad,'/share'));
});
test('selection avoids duplicate, overlapping and excessive folders',()=>{
 const selection=paths.add(['google:A'],'google:B');
 assert.deepEqual(selection,['google:A','google:B']);
 assert.deepEqual(paths.add(selection,'google:A'),selection);
 assert.throws(()=>paths.add(selection,'google:A/nested'));
 assert.throws(()=>paths.add(['google:A/nested'],'google:A'));
 assert.throws(()=>paths.add(Array.from({length:30},(_,i)=>'google:'+i),'google:extra'));
});
