// Regression cases for the two Hvigor executeSql warnings in Journal.migrateTerminal.
// Exercise the checked-in implementation and the real SQL in a disposable in-memory database.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { loadModules, memoryStore, native, parse } from './runtime.mjs'

const origin = 'http://127.0.0.1:18084'
const old = '7:false:20:sales'
const key = origin + '|7:20'
const settings = JSON.stringify({v:1,title:'验收收银台',scope:{accountId:7,companyId:20,server:'packaged'},
  defaultFundId:null,promptPrint:false,autoFocusScan:true})

for (const step of ['insert','delete']) for (const mode of ['throw','reject']) {
  test('Journal legacy preference ' + step + ' ' + mode + ' preserves data and permits a retry',async t=>{
    const {db,rdb}=memoryStore()
    t.after(()=>db.close())
    const get=rdb.getRdbStore
    let inject=false,hits=0
    rdb.getRdbStore=async (...args)=>{
      const raw=await get(...args)
      return {...raw,executeSql(sql,params){
        const write=sql.startsWith('INSERT OR IGNORE INTO recent')?'insert':
          sql.startsWith("DELETE FROM recent WHERE kind='pos' AND")?'delete':'other'
        if(inject && step===write){
          ++hits
          const problem=new Error('Synthetic local storage failure')
          if(mode==='throw')throw problem
          return Promise.reject(problem)
        }
        return raw.executeSql(sql,params)
      }}
    }
    const load=loadModules({'@kit.ArkData':{relationalStore:rdb},[native+'core/Target']:{ORIGIN:origin}})
    const {Journal}=load(native+'device/Journal')
    const cache=new Journal({})
    const read=()=>cache.run(old,'recall',JSON.stringify({kind:'pos',value:''}))
    assert.equal(parse(await read()),'')
    const put=db.prepare('INSERT INTO recent(scope,kind,value,touched) VALUES(?,?,?,?)')
    const inspect=()=>db.prepare("SELECT scope,value FROM recent WHERE kind='pos' ORDER BY scope")
      .all().map(item=>[item.scope,item.value])
    const source=origin+'|'+old,other=origin+'|7:false:200:sales'
    put.run(source,'pos',settings,42)
    put.run(other,'pos','其他企业',77)
    const before=inspect()
    inject=true
    const result=await read()
    assert.equal(hits,1)
    assert.equal(result.status,507)
    assert.deepEqual(parse(result),{code:'local',error:'本机草稿不可用，请及时存至服务器'})
    assert.deepEqual(inspect(),step==='insert'?before:[[key,settings],...before])
    inject=false
    // A second call on the same queue has to recover without losing the original or touching peers.
    assert.equal(parse(await read()),settings)
    assert.equal(parse(await read()),settings)
    assert.deepEqual(inspect(),[[key,settings],[other,'其他企业']])
  })
}
