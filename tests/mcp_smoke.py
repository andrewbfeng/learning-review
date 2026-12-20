import asyncio
import os
import sys
import tempfile
import threading
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from app.server import serve


async def test(home):
    client = StdioServerParameters(command=sys.executable,args=[str(root/'client/notebook_mcp.py')],
                                   env={'HOME':str(home),'LR_STAGE':'demo'})
    async with stdio_client(client) as streams, ClientSession(*streams) as session:
        await session.initialize()
        assert {t.name for t in (await session.list_tools()).tools} == {'question_save','attempt_record','notebook_query'}
        async def invoke(name, **args):
            result = await session.call_tool(name,args)
            assert not result.isError, result
            return result.structuredContent
        q = await invoke('question_save',request_id='q',subject='数学',question='2x=6')
        args = dict(request_id='a',question_id=q['question_id'],answer='x=4',outcome='错误')
        a = await invoke('attempt_record',**args)
        assert a==await invoke('attempt_record',**args)
        rows = (await invoke('notebook_query',mode='错题'))['rows']
        assert len(rows)==1 and rows[0]['answer']=='x=4'
        print('MCP stdio → HTTP → SQLite passed')


with tempfile.TemporaryDirectory() as tmp:
    home=Path(tmp)
    folder=home/'.config'/'learning-review'
    folder.mkdir(parents=True)
    path=folder/'demo.password'
    path.write_text(os.urandom(24).hex())
    path.chmod(0o600)
    app=serve(home/'test.db',18731,path.read_text(),'demo','fixture')
    threading.Thread(target=app.serve_forever,daemon=True).start()
    try:
        asyncio.run(test(home))
    finally:
        app.shutdown()
