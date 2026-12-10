"""Synthetic end-of-pass partial retrieval: preserve a fresh retry, not stale prices."""
import asyncio,copy,unittest
from unittest.mock import patch,Mock,AsyncMock
import monitor
from ebay_access import BrowseAccess,MonitorPassBudget
import test_validation_resume as resume_fixtures

class PartialDeadlineResumeTests(unittest.TestCase):
    setUp=resume_fixtures.ValidationResumeTests.setUp
    fixture=resume_fixtures.ValidationResumeTests.fixture
    run_loop=resume_fixtures.ValidationResumeTests.run_loop

    def test_partial_candidate_retries_the_source_alias_with_fresh_price(self):
        searches,row,details=self.fixture();aliases=['alias one','alias two'];calls=[];round_no=[0]
        parent=MonitorPassBudget(120,clock=lambda:self.clock[0]);token=MonitorPassBudget.current.set(parent)
        def fetch(search,**kwargs):
            if not search.get('_variant_child'):
                if search['id']=='b':return [],None
                return monitor._fetch_html_primary(search,force=True,allow_api=False)
            alias=search['_query_override'];calls.append((round_no[0],alias))
            if alias==aliases[0]:return [copy.deepcopy(row)],None
            if round_no[0]==0:self.clock[0]=90;return [],'pass_deferred'
            return [],None
        send=AsyncMock(return_value=True)
        try:
            self.clock[0]=85
            with patch.object(monitor,'_search_query_variants',return_value=aliases),patch.object(monitor,'_ebay_api_configured',return_value=False),patch.object(monitor,'record_search_run'):
                self.run_loop(fetch,Mock(side_effect=AssertionError('deadline prevents description read')),send)
            send.assert_not_awaited()
            state=self.access.state();self.assertIn('a|'+monitor.EBAY_MARKETPLACE_ID,state['normal_validation_resume'])
            self.assertEqual(0,state['normal_aliases']['a|'+monitor.EBAY_MARKETPLACE_ID]['next'])
            self.access=BrowseAccess();self.clock[0]=0;round_no[0]=1
            changed=copy.deepcopy(details);changed['price']['value']='85'
            with patch.object(monitor,'_search_query_variants',return_value=aliases),patch.object(monitor,'_ebay_api_configured',return_value=False),patch.object(monitor,'record_search_run'):
                self.run_loop(fetch,lambda _:copy.deepcopy(changed),send)
            self.assertEqual(aliases[0],next(alias for n,alias in calls if n==1));send.assert_not_awaited()
            self.assertFalse(self.access.state().get('normal_validation_resume'))
        finally:MonitorPassBudget.current.reset(token)

    def test_partial_all_formats_retry_preserves_the_origin_format(self):
        searches,row,details=self.fixture();searches[0]['filters']['listing_type']='all';aliases=['alias one','alias two'];calls=[]
        parent=MonitorPassBudget(120,clock=lambda:self.clock[0]);token=MonitorPassBudget.current.set(parent)
        def fetch(search,**kwargs):
            if not search.get('_variant_child'):
                return monitor._fetch_html_primary(search,force=True,allow_api=False)
            key=(search['filters']['listing_type'],search['_query_override']);calls.append(key)
            if key==('buy_now',aliases[0]):return [copy.deepcopy(row)],None
            self.clock[0]=90;return [],'pass_deferred'
        try:
            self.clock[0]=85
            with patch.object(monitor,'_search_query_variants',return_value=aliases),patch.object(monitor,'_ebay_api_configured',return_value=False),patch.object(monitor,'record_search_run'):
                self.run_loop(fetch,Mock(side_effect=AssertionError('deadline prevents description read')),AsyncMock())
            state=self.access.state();self.assertEqual([('buy_now','alias one'),('auction','alias one')],calls)
            self.assertIn('a|'+monitor.EBAY_MARKETPLACE_ID,state['normal_validation_resume'])
            self.assertEqual(0,state['normal_aliases']['a|'+monitor.EBAY_MARKETPLACE_ID]['next'])
        finally:MonitorPassBudget.current.reset(token)

    def test_disabled_or_over_limit_partial_rows_do_not_pin_priority(self):
        for notify,price in ((False,40),(True,90)):
            with self.subTest(notify=notify,price=price):
                self.access.save({})
                searches,row,details=self.fixture();searches[0]['notify']=notify;row['price']=price;row['total_price']=price+5
                parent=MonitorPassBudget(120,clock=lambda:self.clock[0]);token=MonitorPassBudget.current.set(parent);self.clock[0]=85
                def fetch(s,**kwargs):
                    self.clock[0]=90
                    return [copy.deepcopy(row)],'pass_deferred'
                try:
                    self.run_loop(fetch,Mock(side_effect=AssertionError('no details at deadline')),AsyncMock())
                    self.assertFalse(self.access.state().get('normal_validation_resume'))
                finally:MonitorPassBudget.current.reset(token);self.clock[0]=0

    def test_malformed_partial_is_retried_without_logging_or_reusing_a_price(self):
        searches,row,details=self.fixture();parent=MonitorPassBudget(120,clock=lambda:self.clock[0]);token=MonitorPassBudget.current.set(parent);self.clock[0]=85
        def fetch(s,**kwargs):self.clock[0]=90;return [copy.deepcopy(row)],'pass_deferred'
        try:
            with patch.object(monitor,'filter_results',side_effect=ValueError('synthetic malformed page')):
                self.run_loop(fetch,Mock(side_effect=AssertionError('no details at deadline')),AsyncMock())
            state=self.access.state();self.assertIn('a|'+monitor.EBAY_MARKETPLACE_ID,state['normal_validation_resume'])
            self.assertTrue(all(isinstance(v,(int,float)) for v in state['normal_validation_resume'].values()))
        finally:MonitorPassBudget.current.reset(token)

    def test_already_notified_partial_does_not_pin_priority(self):
        searches,row,details=self.fixture();parent=MonitorPassBudget(120,clock=lambda:self.clock[0]);token=MonitorPassBudget.current.set(parent);self.clock[0]=85
        def fetch(s,**kwargs):self.clock[0]=90;return [copy.deepcopy(row)],'pass_deferred'
        try:
            with patch.object(monitor,'get_seen_entry',return_value={'initial':True}):
                self.run_loop(fetch,Mock(side_effect=AssertionError('no details at deadline')),AsyncMock())
            self.assertFalse(self.access.state().get('normal_validation_resume'))
        finally:MonitorPassBudget.current.reset(token)

    def test_partial_search_with_time_remaining_removes_temporary_resume_fields(self):
        searches,row,details=self.fixture();row['_normal_resume_context']='a'*64;row['_normal_resume_index']=0
        parent=MonitorPassBudget(200,clock=lambda:self.clock[0]);token=MonitorPassBudget.current.set(parent)
        try:
            def fetch(search,**kwargs):self.clock[0]=21;return [copy.deepcopy(row)],'pass_deferred'
            with patch.object(monitor,'browse_access',self.access),patch.object(monitor,'fetch_ebay_ex',side_effect=fetch):
                rows,error=asyncio.run(monitor._fetch_normal_slice(searches[0]))
            self.assertEqual('search_deferred',error)
            self.assertNotIn('_normal_resume_context',rows[0]);self.assertNotIn('_normal_resume_index',rows[0])
        finally:MonitorPassBudget.current.reset(token)

    def test_completed_alias_union_does_not_expose_temporary_resume_fields(self):
        searches,row,details=self.fixture();search=monitor._normal_discovery_search(searches[0]);aliases=['first','second']
        parent=MonitorPassBudget(120,clock=lambda:self.clock[0]);token=MonitorPassBudget.current.set(parent)
        try:
            with patch.object(monitor,'browse_access',self.access),patch.object(monitor,'_search_query_variants',return_value=aliases),patch.object(monitor,'_ebay_api_configured',return_value=False),patch.object(monitor,'record_search_run'),patch.object(monitor,'fetch_ebay_ex',return_value=([copy.deepcopy(row)],None)):
                rows,error=monitor._fetch_html_primary(search,force=True,allow_api=False)
            self.assertIsNone(error);self.assertTrue(rows)
            self.assertTrue(all('_normal_resume_context' not in r and '_normal_resume_index' not in r for r in rows))
        finally:MonitorPassBudget.current.reset(token)

if __name__=='__main__':unittest.main()
