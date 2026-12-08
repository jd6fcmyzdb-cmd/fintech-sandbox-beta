from contextlib import closing
from pathlib import Path
from unittest.mock import patch,MagicMock
import base64,io,json,os,sys,tempfile,unittest
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from accounts import Accounts
from capture_ai import CaptureAI,CaptureLimit,validate_image,review_image_result

def payload():
    stream=io.BytesIO();Image.new('RGB',(120,100),'white').save(stream,format='PNG')
    return dict(image=base64.b64encode(stream.getvalue()).decode(),mime_type='image/png',names_only_confirmed=True)

class ImageCaptureTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.accounts=Accounts(self.tmp.name);_,token=self.accounts.authenticate('fixture','fixture-password',True)
        self.user=self.accounts.session(token)['id']
        env=patch.dict(os.environ,{'GEMINI_API_KEY':'fixture-secret','SANDBOX_AI_ENABLED':'1','GEMINI_CAPTURE_MODEL':'gemini-3.5-flash-lite','AI_CAPTURE_TEST_USERNAME':''})
        env.start();self.addCleanup(env.stop);self.ai=CaptureAI(self.accounts)

    def test_image_validation_is_bounded_and_reencodes(self):
        encoded=validate_image(payload());image=Image.open(io.BytesIO(base64.b64decode(encoded)));self.assertEqual(image.format,'JPEG');self.assertEqual(image.size,(120,100))
        for change in [dict(names_only_confirmed=False),dict(image='not-an-image'),dict(image='x'*1_100_001),dict(mime_type='image/svg+xml'),dict(extra='untrusted')]:
            with self.subTest(change=list(change)),self.assertRaises(ValueError):validate_image(dict(payload(),**change))
        with self.assertRaises(ValueError):self.ai.analyze_image(self.user,dict(payload(),names_only_confirmed=False))
        self.assertEqual(self.ai.state(self.user)['remaining'],3)

    def test_catalog_validation_filters_unrelated_guesses_numbers_and_uncertainty(self):
        response=dict(names_only=True,matches=[dict(name='엔비디아',symbol='NVDA',certainty='clear',quantity='999'),dict(name='엔비디아',symbol='TSLA',certainty='clear'),dict(name='삼성전자',symbol='005930',certainty='uncertain')])
        result=review_image_result(response);self.assertEqual(result['rows'],[dict(symbol='NVDA',name='엔비디아')]);self.assertEqual(len(result['uncertain']),2)
        # Additional screen content must not veto recognizable stock names.
        self.assertEqual(review_image_result(dict(response,names_only=False))['rows'],result['rows'])
        self.assertEqual(review_image_result(dict(matches=[]))['rows'],[])
        self.assertNotIn('999',json.dumps(result))

    def test_direct_image_uses_existing_atomic_quota_and_never_saves_portfolio(self):
        with patch.object(self.ai,'generate_image',return_value=dict(names_only=True,matches=[dict(name='AMD',symbol='AMD',certainty='clear')])) as generate:
            for _ in range(3):self.assertEqual(self.ai.analyze_image(self.user,payload())['rows'][0]['symbol'],'AMD')
            with self.assertRaises(CaptureLimit):self.ai.analyze_image(self.user,payload())
            self.assertEqual(generate.call_count,3)
        self.assertEqual(self.ai.state(self.user)['remaining'],0)
        with closing(self.accounts.connect()) as db:self.assertEqual(db.execute('SELECT count(*) FROM ai_usage').fetchone()[0],1)

    def test_request_contains_image_not_key_or_account_and_strips_metadata(self):
        response=MagicMock(status_code=200);response.iter_content.return_value=[json.dumps({'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(dict(names_only=True,matches=[]))}]}}]}).encode()]
        with patch('capture_ai.requests.Session') as factory:
            session=factory.return_value.__enter__.return_value;session.post.return_value.__enter__.return_value=response
            self.ai.analyze_image(self.user,payload())
        body=session.post.call_args.kwargs['json'];self.assertIn('inlineData',body['contents'][0]['parts'][1]);self.assertNotIn('fixture-secret',json.dumps(body));self.assertFalse(session.post.call_args.kwargs['allow_redirects']);self.assertFalse(session.trust_env)
        self.assertNotIn('names_only',body['generationConfig']['responseJsonSchema']['properties'])
        self.assertIn('Do not reject the image',body['contents'][0]['parts'][0]['text'])
        self.assertEqual(session.post.call_args.kwargs['headers']['x-goog-api-key'],'fixture-secret')

if __name__=='__main__':unittest.main()
