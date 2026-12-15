"""Offline provider tests; never connect to OpenAI or send email."""
import os
import unittest
from unittest.mock import Mock, patch
import requests
import agent

class OpenAIIntegration(unittest.TestCase):
    def reply(self, content, finish='stop', refusal=None):
        response = Mock()
        response.json.return_value = {'choices':[{'finish_reason':finish,'message':{'content':content,'refusal':refusal}}]}
        return response

    def test_no_key_no_request(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY':''}), patch('agent.requests.post') as post:
            self.assertIsNone(agent.llm_json('JSON only','test'))
            post.assert_not_called()

    def test_provider_request(self):
        with patch.dict(os.environ, {'OPENAI_API_KEY':'fake-test-key','OPENAI_MODEL':'gpt-6-luna'}), patch('agent.requests.post',return_value=self.reply('{"ok":true}')) as post:
            self.assertEqual(agent.llm_json('JSON only','test',64),{'ok':True})
            args, kwargs = post.call_args
            self.assertEqual(args[0], 'https://api.openai.com/v1/chat/completions')
            self.assertEqual(kwargs['headers']['Authorization'], 'Bearer fake-test-key')
            self.assertEqual(kwargs['json']['model'], 'gpt-6-luna')
            self.assertEqual(kwargs['json']['max_completion_tokens'],64)
            self.assertFalse(kwargs['json']['store'])
            self.assertEqual(kwargs['json']['response_format'],{'type':'json_object'})
            self.assertEqual(kwargs['json']['reasoning_effort'],'none')

    def test_failures_fall_back(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'fake-test-key'}):
            for response in (self.reply('not JSON'),self.reply('[]'),self.reply('{"ok":true}', 'length'),self.reply(None,refusal='refused')):
                with patch('agent.requests.post',return_value=response):
                    self.assertIsNone(agent.llm_json('JSON only','test'))
            with patch('agent.requests.post',side_effect=requests.Timeout):
                self.assertIsNone(agent.llm_json('JSON only','test'))
            r=Mock(); r.raise_for_status.side_effect=requests.HTTPError('429')
            with patch('agent.requests.post',return_value=r):
                self.assertIsNone(agent.llm_json('JSON only','test'))

    def test_draft_signature_and_fallback(self):
        sig={'company':'Example','signal_type':'staffing_requirement','roles':['Data Engineer'],'skills':['sql']}
        with patch.dict(os.environ,{'OPENAI_API_KEY':'fake-test-key'}), patch('agent.requests.post',return_value=self.reply('{"subject":"Data Engineer requirement","body":"Hi, can we discuss your requirement?"}')):
            subject,body,notes=agent.draft(sig)
            self.assertEqual(subject,'Data Engineer requirement')
            self.assertIn('unsubscribe',body)
        with patch.dict(os.environ,{'OPENAI_API_KEY':''}):
            subject,body,notes=agent.draft(sig)
            self.assertIn('Template draft',notes)
            self.assertIn('unsubscribe',body)

    def test_extraction_retains_email_safety(self):
        with patch.dict(os.environ,{'OPENAI_API_KEY':'fake-test-key'}), patch('agent.requests.post',return_value=self.reply('{"relevant":true,"signal_type":"staffing_requirement","contact_email":"invented@example.test"}')):
            data=agent.analyze('Hiring a data engineer with SQL')
            self.assertEqual(data['analysis_mode'],'ai')
            self.assertEqual(data['contact_email'],'')

if __name__=='__main__': unittest.main(verbosity=2)
