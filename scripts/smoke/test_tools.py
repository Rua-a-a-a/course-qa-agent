"""Independent local tool acceptance; no DeepSeek request, no index mutation."""
import json
from app.tools import execute_tool, tool_specs


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def call(name, args):
    result = execute_tool(name, args)
    require(result['ok'], f"{name}: {result['error']}")
    return result['data']


def main():
    require(len(tool_specs()) == 3, '工具注册数量错误')
    print('Tool registry: PASS')
    c = call('course_info', {'query_type':'coverage'})['coverage']
    require(c['planned_chapters']==list(range(1,9)) and c['initial_validation_chapters']==[1,2,3] and c['accepted_corpus_chapters']==[1,2,3], '课程范围错误')
    print('Course info (Q18): PASS; planned=1-8; current=1-3')
    value=call('calculator', {'expression':'3×6'})['result']
    require(value==18, '计算错误')
    require(not execute_tool('calculator',{'expression':'1/0'})['ok'], '除零未拦截')
    require(not execute_tool('calculator',{'expression':'__import__("os")'})['ok'], '非法表达式未拦截')
    print('Calculator (Q19): PASS; 3×6=18; invalid expressions rejected')
    data=call('knowledge_base_search', {'query':'瀑布模型与快速原型模型的主要区别是什么？'})
    hits={h['chunk_id']:h for h in data['hits']}
    required={'ch1_p15-15_body_text_0037','ch1_p16-17_body_text_0042','ch1_p17-17_body_text_0044'}
    require(required.issubset(hits), 'Q06必要证据缺失：'+str(sorted(required-set(hits))))
    require(all(hits[cid].get('printed_pages') and hits[cid].get('source_file') and hits[cid].get('text') for cid in required),'检索元数据缺失')
    print('Knowledge search (Q06): PASS; result_count='+str(data['result_count']))
    for cid in sorted(required):
        h=hits[cid]
        print('  '+cid+' | '+h['retrieval_method']+' | printed_pages='+str(h['printed_pages']))
    figure=call('knowledge_base_search',{'query':'图1.1'})
    require(len(figure['hits'])==1 and figure['hits'][0].get('asset_no')=='图1.1' and figure['hits'][0].get('image_path'),'图表精确检索错误')
    print('Exact asset: PASS')
    missing=call('knowledge_base_search',{'query':'图1.99'})
    require(not missing['hits'] and missing['missing_asset_numbers']==['图1.99'],'不存在图表处理错误')
    print('Missing asset: PASS')
    invalid=execute_tool('knowledge_base_search',{'query':'测试','chapter_filter':4})
    require(not invalid['ok'] and invalid['error']['code']=='invalid_arguments','范围校验错误')
    print('Parameter validation: PASS')
    print('Tool smoke test: PASS')


if __name__=='__main__':
    main()
