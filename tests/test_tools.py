import json
import unittest
from unittest.mock import patch
from app.corpus import load_corpus
from app.tools import execute_tool, tool_specs


class ToolRegistryTests(unittest.TestCase):
    def test_function_calling_schemas(self):
        specs = tool_specs()
        self.assertEqual({s['function']['name'] for s in specs}, {'knowledge_base_search', 'course_info', 'calculator', 'current_time'})
        for spec in specs:
            self.assertEqual(spec['type'], 'function')
            self.assertEqual(spec['function']['parameters']['type'], 'object')
            self.assertFalse(spec['function']['parameters']['additionalProperties'])
        json.dumps(specs, ensure_ascii=False, allow_nan=False)

    def test_json_string_dispatch(self):
        r = execute_tool('calculator', '{"expression":"3×6"}')
        self.assertTrue(r['ok'])
        self.assertEqual(r['data']['result'], 18)
        self.assertIsNone(r['error'])

    def test_unknown_tool(self):
        self.assertEqual(execute_tool('not_registered', {})['error']['code'], 'unknown_tool')

    def test_invalid_json(self):
        for value in ('{', '[]', 'null', '{"expression":"1","expression":"2"}', '{"expression":NaN}', ' '*8193, None):
            with self.subTest(value=str(value)[:20]):
                self.assertEqual(execute_tool('calculator', value)['error']['code'], 'invalid_json')

    def test_strict_validation_and_no_secret_echo(self):
        for args in ({}, {'expression': 3}, {'expression': '3', 'secret-value': 'test-secret'}):
            r = execute_tool('calculator', args)
            self.assertEqual(r['error']['code'], 'invalid_arguments')
            self.assertNotIn('test-secret', str(r))
            self.assertNotIn('secret-value', str(r))


class CourseToolTests(unittest.TestCase):
    def setUp(self):
        p = patch("app.tools.course.active_records", return_value=load_corpus())
        p.start()
        self.addCleanup(p.stop)

    def test_coverage(self):
        r = execute_tool('course_info', {'query_type':'coverage'})
        self.assertTrue(r['ok'])
        c = r['data']['coverage']
        self.assertEqual(c['planned_chapters'], list(range(1, 9)))
        self.assertEqual(c['initial_validation_chapters'], [1,2,3])
        self.assertEqual(c['accepted_corpus_chapters'], [1,2,3])
        self.assertEqual(c['not_yet_in_corpus'], [4,5,6,7,8])

    def test_chapters_match_real_corpus(self):
        r = execute_tool('course_info', {})
        self.assertTrue(r['ok'])
        self.assertEqual({x['chapter_no']:x['chapter_title'] for x in r['data']['chapters']}, {x['chapter_no']:x['chapter_title'] for x in load_corpus()})
        self.assertEqual(r['data']['textbook']['title'], '软件工程导论（第6版）')

    def test_unknown_query_type(self):
        self.assertEqual(execute_tool('course_info', {'query_type':'unknown'})['error']['code'], 'invalid_arguments')


class CalculatorTests(unittest.TestCase):
    def test_operations(self):
        for expr, expected in [('3×6',18), ('（20＋5）÷2',12.5), ('2^3',8), ('2**3**2',512), ('-3+5*2',7), ('10//3',3), ('10%3',1), ('1e2+1',101), ('2**-2',0.25)]:
            with self.subTest(expr=expr):
                r = execute_tool('calculator', {'expression':expr})
                self.assertTrue(r['ok'], r)
                self.assertEqual(r['data']['result'],expected)

    def test_reject_code_and_non_arithmetic(self):
        for expr in ['__import__("os")', 'open("test")', 'True', '1j', '[1][0]', '1<2', '2;3', '1 # comment', '1\n+2', '2^^3']:
            with self.subTest(expr=expr):
                self.assertEqual(execute_tool('calculator',{'expression':expr})['error']['code'],'calculation_error')

    def test_invalid_math_and_limits(self):
        for expr in ['1/0','1%0','1//0','0**-1','(-1)**0.5','1e999','2**1000000','10**101','1e100*1e100','(1+2','1+'*35+'1', '   ']:
            with self.subTest(expr=expr):
                self.assertEqual(execute_tool('calculator',{'expression':expr})['error']['code'],'calculation_error')
        self.assertEqual(execute_tool('calculator',{'expression':'1'*129})['error']['code'],'invalid_arguments')


class KnowledgeToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = load_corpus()

    def test_preserves_hits_and_search_options(self):
        hits = [dict(r, retrieval_method=method, similarity=score) for r,method,score in [(self.records[36],'dense',0.8),(self.records[41],'comparison_side',0.7),(self.records[43],'adjacent_context',None)]]
        with patch('app.store.knowledge_base_search', return_value=hits) as backend:
            r = execute_tool('knowledge_base_search',{'query':' 比较模型 ', 'chapter_filter':1,'top_k':3})
        self.assertTrue(r['ok'],r)
        self.assertEqual(r['data']['hits'],hits)
        self.assertEqual(r['data']['result_count'],3)
        backend.assert_called_once_with(query='比较模型',top_k=3,chapter=1,chunk_type=None,expand_context=True,context_window=2,comparison_expansion=True,comparison_top_k=3)


    def test_named_technical_anchor_check_blocks_when_all_camel_case_terms_are_absent(self):
        from app.tools.knowledge import check_named_technical_anchors
        with patch("app.tools.knowledge.active_records", return_value=[
            {"text": "软件开发成本估计与瀑布模型。"},
            {"text": "数据流图包含处理、数据存储和数据流。"},
        ]):
            check = check_named_technical_anchors(
                "教材是否提供 LangGraph 编写 ReAct Agent 的代码步骤？"
            )
        self.assertTrue(check["applied"])
        self.assertTrue(check["blocked"])
        self.assertEqual(check["missing_anchors"], ["LangGraph", "ReAct"])

    def test_named_technical_anchor_check_does_not_block_if_anchor_exists(self):
        from app.tools.knowledge import check_named_technical_anchors
        with patch("app.tools.knowledge.active_records", return_value=[
            {"text": "教材包含LangGraph的介绍。"},
        ]):
            check = check_named_technical_anchors("LangGraph 与 ReAct 有什么区别？")
        self.assertFalse(check["blocked"])
        self.assertEqual(check["matched_anchors"], ["LangGraph"])
        self.assertEqual(check["missing_anchors"], ["ReAct"])

    def test_reject_invalid_args_without_retrieval(self):
        with patch('app.store.knowledge_base_search') as backend:
            for args in ({'query':' '},{'query':'测试','chapter_filter':0},{'query':'测试','chapter_filter':True},{'query':'测试','chapter_filter':1.0},{'query':'测试','top_k':0},{'query':'测试','top_k':11},{'query':'测试','top_k':'5'},{'query':'测试','top_k':True},{'query':'测试','chunk_type':'unknown'}):
                with self.subTest(args=args):
                    self.assertEqual(execute_tool('knowledge_base_search',args)['error']['code'],'invalid_arguments')
            backend.assert_not_called()

    def test_exact_asset_provenance_and_missing(self):
        hit = next(dict(r,retrieval_method='exact_asset_no',similarity=None) for r in self.records if r.get('asset_no')=='图1.1')
        with patch('app.store.knowledge_base_search',return_value=[hit]):
            r = execute_tool('knowledge_base_search',{'query':'图1.1和图1.99'})
        self.assertTrue(r['ok'])
        self.assertEqual(r['data']['missing_asset_numbers'],['图1.99'])
        self.assertEqual(r['data']['hits'][0]['image_path'],hit['image_path'])
        self.assertEqual(r['data']['hits'][0]['printed_pages'],hit['printed_pages'])

    def test_empty_is_not_error(self):
        with patch('app.store.knowledge_base_search',return_value=[]):
            r = execute_tool('knowledge_base_search',{'query':'图1.99'})
        self.assertTrue(r['ok'])
        self.assertEqual(r['data']['hits'],[])
        self.assertEqual(r['data']['missing_asset_numbers'],['图1.99'])

    def test_backend_error_redaction(self):
        with patch('app.store.knowledge_base_search',side_effect=RuntimeError('secret private path')):
            r=execute_tool('knowledge_base_search',{'query':'软件危机'})
        self.assertEqual(r['error']['code'],'tool_execution_error')
        self.assertNotIn('secret',str(r))
