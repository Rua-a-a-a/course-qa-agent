import json
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

from app.tools import execute_tool, tool_specs
from app.agent import ReActAgent
from app.agent.trace import TraceLogger
from app.tools.current_time import CurrentTimeResult


class FrozenDatetime(datetime):
    @classmethod
    def now(cls,tz=None):
        value=cls(2026,12,31,16,30,0,tzinfo=timezone.utc)
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)


class FakeLLM:
    def __init__(self):
        self.requests=[]
    def complete(self,messages,*,tools=None,tool_choice=None):
        self.requests.append({"messages":list(messages),"tools":tools})
        if len(self.requests)==1:
            return {"message":{"role":"assistant","content":None,"tool_calls":[
                {"id":"clock1","type":"function","function":{"name":"current_time","arguments":"{}"}}]},
                "finish_reason":"tool_calls","usage":{}}
        tool=json.loads(messages[-1]["content"])
        return {"message":{"role":"assistant","content":tool["data"]["datetime"]+" 北京时间"},
                "finish_reason":"stop","usage":{}}


class CurrentTimeTests(unittest.TestCase):
    def test_registered_and_strict_input(self):
        specs={s["function"]["name"]:s["function"] for s in tool_specs()}
        self.assertEqual(set(specs),{"knowledge_base_search","course_info","calculator","current_time"})
        self.assertFalse(specs["current_time"]["parameters"]["additionalProperties"])
        for args in [{"timezone":"America/New_York"},{"timezone":None},{"timezone":8},{"command":"test"},{"timezone":[]},'[]']:
            with self.subTest(args=args):
                self.assertFalse(execute_tool("current_time",args)["ok"])
        self.assertTrue(execute_tool("current_time",{})["ok"])

    def test_timezone_date_rollover(self):
        with patch("app.tools.current_time.datetime",FrozenDatetime):
            values=[execute_tool("current_time",a)["data"] for a in ({},{"timezone":"Asia/Tokyo"},{"timezone":"UTC"})]
        self.assertEqual([r["datetime"] for r in values],[
            "2027-01-01T00:30:00+08:00","2027-01-01T01:30:00+09:00","2026-12-31T16:30:00+00:00"])
        self.assertEqual([r["weekday"] for r in values],["星期五","星期五","星期四"])
        instants=[datetime.fromisoformat(r["datetime"]) for r in values]
        self.assertEqual(len(set(instants)),1)

    def test_real_system_clock(self):
        before=datetime.now(timezone.utc).replace(microsecond=0)
        result=execute_tool("current_time",{"timezone":"UTC"})
        after=datetime.now(timezone.utc)
        self.assertTrue(result["ok"])
        value=datetime.fromisoformat(result["data"]["datetime"])
        self.assertTrue(before<=value<=after)
        self.assertEqual(value.utcoffset(),timedelta(0))

    def test_agent_loop_and_sanitized_trace(self):
        llm=FakeLLM()
        with patch("app.tools.current_time.datetime",FrozenDatetime):
            result=ReActAgent(llm_client=llm).run("现在北京时间几点？")
        trace=result.tool_trace[0]
        self.assertIn("必须调用 current_time",llm.requests[0]["messages"][0]["content"])
        self.assertEqual(trace["tool_name"],"current_time")
        self.assertEqual(trace["arguments_summary"],{"timezone":"Asia/Shanghai"})
        self.assertEqual(trace["result_summary"]["datetime"],"2027-01-01T00:30:00+08:00")
        self.assertEqual(result.citation_status,"not_required")
        self.assertEqual(result.citations,[])
        safe=TraceLogger._safe_tool_event(trace)
        self.assertEqual(safe["result_summary"],trace["result_summary"])
        self.assertEqual(safe["arguments_summary"],trace["arguments_summary"])
        self.assertIn("北京时间",result.answer)

    def test_invalid_time_result_cannot_leak_into_trace(self):
        bad={"timezone":"Asia/Shanghai","datetime":"secret value","weekday":"星期一"}
        self.assertEqual(ReActAgent._result_summary("current_time",{"ok":True,"data":bad}),{"result_type":"invalid_time_result"})
        safe=TraceLogger._safe_tool_event({"tool_name":"current_time","arguments_summary":{"timezone":"secret"},"result_summary":bad})
        self.assertNotIn("secret",json.dumps(safe))
        with self.assertRaises(ValueError):
            CurrentTimeResult.model_validate({"timezone":"Asia/Shanghai","datetime":"2026-12-21T00:00:00+09:00","weekday":"星期一"})

if __name__=="__main__":
    unittest.main()
