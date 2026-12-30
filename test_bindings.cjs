// Run with node test_bindings.cjs. No connection to Figma or private data required.
const fs = require('node:fs')
const vm = require('node:vm')
const assert = require('node:assert/strict')
const code = fs.readFileSync(__dirname+'/plugins/maket/skills/maket/figma-kit.js','utf8')
const allowed = {components:['button','icon'],textStyles:['body'],paintStyles:['text'],variables:['border']}
const required = [{id:'1',key:'button'}, {id:'2',key:'icon'}]
const linked = {boundVariables:{color:{id:'b'}}}
const mock = () => {
  const figma = {
    skipInvisibleInstanceChildren:true, mixed:Symbol('mixed'),
    async getStyleByIdAsync(id) {
      return {type:id==='text'?'PAINT':'TEXT', key:id, remote:true}
    },
    variables:{async getVariableByIdAsync(id) {
      return {remote:id==='b',resolvedType:'COLOR',key:'border'}
    }}
  }
  const kit = vm.runInNewContext(code+'\nmaketKit()',{figma})
  const range = {textStyleId:'body',fills:[{type:'SOLID'}],fillStyleId:'text'}
  const text = {id:'3',type:'TEXT',characters:'abc',getStyledTextSegments:()=>[range]}
  const icon = {id:'2',type:'INSTANCE',visible:false,
    getMainComponentAsync:async()=>({type:'COMPONENT',key:'icon',remote:true})}
  const root = {id:'1',type:'INSTANCE',strokes:[{type:'SOLID',...linked}],
    get children(){return figma.skipInvisibleInstanceChildren?[text]:[text,icon]},
    getMainComponentAsync:async()=>({type:'COMPONENT',key:'variant',remote:true,
      parent:{type:'COMPONENT_SET',key:'button',remote:true}})}
  return {figma,kit,root,text,range,icon}
}
async function run(){
  const m = mock()
  const result = await m.kit.accept(m.root,allowed,required)
  assert.equal(result.instances,2)
  assert.equal(result.styles,2)
  assert.equal(result.variables,1)
  assert.equal(m.figma.skipInvisibleInstanceChildren,true)
  await assert.rejects(m.kit.accept(m.root,allowed,[]),/missingControlPlan/)
  await assert.rejects(m.kit.accept(m.root,{},required),/components/)
  await assert.rejects(m.kit.accept(m.root,allowed,[{id:'2',key:'button'}]),/expectedInstance/)
  const invalid = [
    ['components',({icon})=>{icon.getMainComponentAsync=async()=>({type:'COMPONENT',key:'icon',remote:false})}],
    ['components',({icon})=>{icon.getMainComponentAsync=async()=>({type:'COMPONENT',key:'foreign',remote:true})}],
    ['expectedInstance',({icon})=>{icon.type='FRAME'}],
    ['detachedOrLocal',({icon})=>{icon.type='FRAME';icon.detachedInfo={}}],
    ['textStyles',({text,range})=>{text.getStyledTextSegments=()=>[range,{...range,start:2,textStyleId:''}]}],
    ['textStyles',({figma})=>{figma.getStyleByIdAsync=async()=>({remote:false,type:'TEXT',key:'body'})}],
    ['rawColor',({range})=>{range.fillStyleId=''}],
    ['paintStyles',({range})=>{range.fillStyleId='other'}],
    ['rawColor',({root})=>{root.effects=[{type:'DROP_SHADOW',color:{}}]}],
    ['rawColor',({icon})=>{icon.fills=[{type:'GRADIENT_LINEAR',gradientStops:[linked,{}]}]}],
    ['variables',({root})=>{root.strokes=[{type:'SOLID',boundVariables:{color:{id:'other'}}}]}],
    ['unresolved',({figma})=>{figma.variables.getVariableByIdAsync=async()=>{throw Error('offline')}}]
  ]
  for (const [reason,change] of invalid) {
    const test=mock()
    change(test)
    await assert.rejects(test.kit.accept(test.root,allowed,required),new RegExp(reason))
    assert.equal(test.figma.skipInvisibleInstanceChildren,true)
  }
  console.log('Figma bindings OK, including '+(invalid.length+3)+' rejection cases')
}
run().catch(error=>{console.error(error);process.exitCode=1})
