"""Explicit, non-sending connectivity probes. Can consume search/AI quota."""
import json
import config, store, sources, agent, mailer

NAMES=('search','apollo','ai','graph')


def _check_key(name):
    # Never show an old provider/model verification as proof of OpenAI connectivity.
    return 'check:ai:openai:' + config.get('OPENAI_MODEL', 'gpt-6-luna') if name == 'ai' else 'check:' + name


def status():
    return {name:json.loads(store.kv_get(_check_key(name),'null')) for name in NAMES}


def check(name):
    if name not in NAMES: raise ValueError('Unknown integration')
    try:
        if name=='search':
            sources.web_search('TechNext data analytics',count=1); detail='Search response received.'
        elif name=='apollo':
            sources.apollo_find_people('microsoft.com',['procurement manager'],1); detail='People search response received; enrichment not tested.'
        elif name=='ai':
            data=agent.llm_json('Return only JSON.','Return {"ok": true}',max_tokens=64)
            if not data or data.get('ok') is not True: raise RuntimeError('AI did not return expected JSON')
            detail='OpenAI JSON response received.'
        else:
            mailer.graph_token(); detail='OAuth token obtained; Mail.Send permission and delivery NOT verified.'
        result={'ok':True,'detail':detail,'checked_at':store.now()}
    except Exception as e:
        result={'ok':False,'detail':type(e).__name__+'; check credentials, plan and endpoint configuration.','checked_at':store.now()}
    store.kv_set(_check_key(name),json.dumps(result)); return result
