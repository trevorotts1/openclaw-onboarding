"""Captured active state and single-confirm allocation writes retain both page IDs."""
import unittest
from unittest.mock import Mock, patch

from test_slow_screen import Clock, clocked
from test_split_variant_native import inputs, job
from playwright_recipes import split_variant as native
from skill6_playwright import Stop


def active_inputs(*,traffic=49):
    data=inputs()
    data.update(expected_variant_id='VARIANT',allow_creation=False,expected_active=True,
                active=True,expected_control_traffic=50,control_traffic=traffic,
                traffic_change_authorized=traffic!=50)
    return data


def inventory(traffic=50,active=True):
    return {'variant_present':True,'control_page_id':'CONTROL','variant_page_id':'VARIANT',
            'control_traffic':traffic,'active':active}


def instant(fn,message):
    if not fn():raise Stop(message)


class AllocationLifecycleTests(unittest.TestCase):
    def test_active_reuse_is_read_only_and_receipt_binds_active_fresh_state(self):
        data=active_inputs(traffic=50);step=job(data)['steps'][0]
        with patch.object(native,'read_inventory',return_value=inventory()), \
             patch.object(native,'_create') as create,patch.object(native,'_allocate') as allocate:
            result=native.configure(Mock(),step)
        self.assertEqual(result['status'],'SPLIT_VARIANT_REUSED_AND_REOPENED')
        self.assertEqual(result['control_traffic'],50);self.assertTrue(result['active'])
        create.assert_not_called();allocate.assert_not_called()
        self.assertEqual(native.validate_receipt(result,step),result)

    def test_authorized_update_requires_exact_page_identity_and_independent_readback(self):
        step=job(active_inputs())['steps'][0]
        with patch.object(native,'read_inventory',side_effect=[inventory(),inventory(),inventory(49),inventory(49)]), \
             patch.object(native,'_create') as create,patch.object(native,'_allocate') as allocate:
            result=native.configure(Mock(),step)
        self.assertEqual(result['control_traffic'],49);self.assertEqual(result['variant_traffic'],51)
        self.assertEqual(result['status'],'SPLIT_VARIANT_SAVED_AND_REOPENED')
        allocate.assert_called_once();create.assert_not_called()
        for changed in (dict(inventory(49),variant_page_id='OTHER'),inventory(50)):
            with self.subTest(changed=changed), \
                 patch.object(native,'read_inventory',side_effect=[inventory(),inventory(),inventory(49),changed]), \
                 patch.object(native,'_allocate'),self.assertRaises(Stop):
                native.configure(Mock(),step)

    def test_baseline_drift_never_stages_or_applies(self):
        step=job(active_inputs())['steps'][0]
        with patch.object(native,'read_inventory',return_value=inventory(40)), \
             patch.object(native,'_allocate') as allocate,self.assertRaises(Stop):
            native.configure(Mock(),step)
        allocate.assert_not_called()

    def test_slider_stages_each_exact_percentage_and_applies_once(self):
        for start,wanted,expected_key in ((50,49,'ArrowLeft'),(49,51,'ArrowRight')):
            data=active_inputs(traffic=wanted)
            data['expected_control_traffic']=start
            baseline=inventory(start)
            state={'traffic':start};slider,panel,page=Mock(),Mock(),Mock()
            element=Mock();element.count.return_value=1;element.is_visible.return_value=True
            panel.get_by_text.return_value=element;panel.get_by_role.return_value=element
            def press(key,**kwargs):state['traffic']+=1 if key=='ArrowRight' else -1
            slider.press.side_effect=press
            with self.subTest(start=start,wanted=wanted), \
                 patch.object(native,'_ui_state',return_value={key:baseline[key] for key in ('variant_present','control_traffic','active')}), \
                 patch.object(native,'_overview',return_value=(panel,Mock(),Mock())), \
                 patch.object(native,'_slider',side_effect=lambda _:(slider,state['traffic'])), \
                 patch.object(native,'_apply') as apply,patch.object(native,'wait_until',side_effect=instant):
                native._allocate(page,data,baseline)
            self.assertEqual(state['traffic'],wanted)
            self.assertEqual(slider.press.call_count,abs(wanted-start))
            self.assertEqual(slider.press.call_args.args,(expected_key,))
            apply.assert_called_once_with(page,panel)

    def test_inactive_activation_uses_start_then_existing_apply_without_recreating_variant(self):
        data=inputs();data.update(expected_variant_id='VARIANT',allow_creation=False,
                                 active=True,control_traffic=50,traffic_change_authorized=True)
        baseline=inventory(100,False)
        page,panel,start,element,slider=Mock(),Mock(),Mock(),Mock(),Mock()
        start.count.return_value=element.count.return_value=1
        start.is_visible.return_value=element.is_visible.return_value=True
        panel.get_by_role.side_effect=lambda role,**kwargs:start if kwargs.get('name')=='Start split test' else element
        panel.get_by_text.return_value=element
        with patch.object(native,'_ui_state',return_value={key:baseline[key] for key in ('variant_present','control_traffic','active')}), \
             patch.object(native,'_overview',return_value=(panel,Mock(),Mock())), \
             patch.object(native,'_slider',return_value=(slider,50)), \
             patch.object(native,'click') as click,patch.object(native,'_apply') as apply, \
             patch.object(native,'wait_until',side_effect=instant):
            native._allocate(page,data,baseline)
        click.assert_called_once_with(start);slider.press.assert_not_called()
        apply.assert_called_once_with(page,panel)


class ActiveInventoryTests(unittest.TestCase):
    def test_running_marker_and_full_statistics_prove_saved_active_shape(self):
        panel,start,running,apply,stats=Mock(),Mock(),Mock(),Mock(),Mock()
        start.count.return_value=0;apply.count.return_value=0
        running.count.return_value=stats.count.return_value=1
        running.is_visible.return_value=stats.is_visible.return_value=True
        panel.get_by_role.side_effect=lambda role,**kwargs:apply if kwargs.get('name')=='Apply' else start
        panel.get_by_text.return_value=running
        panel.locator.return_value=stats
        with patch.object(native,'_overview',return_value=(panel,Mock(),Mock())), \
             patch.object(native,'_variant_present',return_value=True), \
             patch.object(native,'_slider',return_value=(Mock(),50)):
            self.assertEqual(native._ui_state(Mock(),active_inputs()),
                             {'variant_present':True,'control_traffic':50,'active':True})
            stats.count.return_value=0
            with clocked(Clock()),self.assertRaisesRegex(Stop,'statistics'):
                native._ui_state(Mock(),active_inputs())
            stats.count.return_value=1;apply.count.return_value=1
            with self.assertRaisesRegex(Stop,'still staged'):
                native._ui_state(Mock(),active_inputs())


class ConfirmationTests(unittest.TestCase):
    def exercise(self,kinds):
        page,panel,button=Mock(),Mock(),Mock()
        state={'staged':True,'listener':None};dialogs=[]
        button.count.side_effect=lambda:int(state['staged'])
        button.is_visible.return_value=True;button.is_enabled.return_value=True
        panel.get_by_role.return_value=button
        page.on.side_effect=lambda event,listener:state.update(listener=listener)
        for kind in kinds:
            dialog=Mock();dialog.type=kind
            dialog.accept.side_effect=lambda:state.update(staged=False)
            dialogs.append(dialog)
        def click(_):
            for dialog in dialogs:state['listener'](dialog)
        with patch.object(native,'click',side_effect=click),patch.object(native,'wait_until',side_effect=instant):
            try:result=native._apply(page,panel)
            except Stop as error:result=error
        page.remove_listener.assert_called_once_with('dialog',state['listener'])
        return result,dialogs

    def test_only_one_confirm_from_apply_is_accepted(self):
        result,dialogs=self.exercise(['confirm'])
        self.assertIsNone(result);dialogs[0].accept.assert_called_once();dialogs[0].dismiss.assert_not_called()

    def test_missing_wrong_or_second_dialog_is_never_silently_accepted(self):
        for kinds in ([],['alert'],['confirm','confirm']):
            with self.subTest(kinds=kinds):
                result,dialogs=self.exercise(kinds)
                self.assertIsInstance(result,Stop)
                if kinds==['alert']:dialogs[0].dismiss.assert_called_once();dialogs[0].accept.assert_not_called()
                if len(kinds)>1:dialogs[1].dismiss.assert_called_once();dialogs[1].accept.assert_not_called()


class Part:
    """One part of the overview that is on the screen from its own moment on, as the real editor draws it."""
    def __init__(self,screen,*names):self.screen,self.names=screen,names
    def count(self):return sum(self.screen.shown(name) for name in self.names)
    def is_visible(self):return self.count()==1
    def is_enabled(self):return True
    def nth(self,_):return self
    def wait_for(self,**_):
        if not self.is_visible():raise TimeoutError(self.names)
    def click(self,**_):self.screen.clicked(self.names[0])
    def get_attribute(self,name):
        return {'aria-valuemin':'0','aria-valuemax':'100','aria-disabled':'false',
                'aria-orientation':'horizontal','aria-valuenow':'100'}[name]


class Card(Part):
    def __init__(self,screen,kind):super().__init__(screen,'cards');self.kind=kind
    def get_by_text(self,text,**_):return Part(self.screen,text if text==self.kind else 'nothing')
    def get_by_role(self,role,name,**_):return Part(self.screen,self.kind+' '+name)


class Screen:
    """The overview; at = the second each part is drawn, None = never."""
    def __init__(self,clock,**at):
        self.clock,self.url,self.coming=clock,inputs()['start_url'],None
        names=('panel','cards','Approved funnel','Approved page','https://example.com/approved',
               'CONTROL','VARIATION','CONTROL Edit','VARIATION Create variation')
        self.at={**{name:0 if name in ('panel','cards') else 1 for name in names},**at}
    def shown(self,name):return self.at.get(name) is not None and self.clock.t>=self.at[name]
    def wait_for_timeout(self,_):
        # As in the browser: url moves on only while it is listened to.
        if self.coming:self.url,self.coming=self.coming,None
    def go_back(self,**_):self.coming=inputs()['start_url']
    def clicked(self,name):
        later=self.clock.t+1
        if name=='CONTROL Edit':self.coming='https://app.convertandflow.com/location/LOC/page-builder/CONTROL'
        if name=='VARIATION Create variation':
            self.at.update({'VARIATION '+n:later for n in ('Duplicate Control Page','Use existing','Create from blank','Cancel')})
        if name=='VARIATION Duplicate Control Page':
            self.at.update({'VARIATION Create variation':None,'VARIATION Edit':later,'made':later})
    def locator(self,selector):
        if selector=='#funnel-page-card':return Cards(self)
        return Panel(self) if selector.startswith('#steps-tab') else Part(self,selector)
    def get_by_text(self,text,**_):return Part(self,text)
    def get_by_role(self,role,name=None,**_):return Part(self,name or role)


class Panel(Part):
    def __init__(self,screen):super().__init__(screen,'panel')
    def locator(self,selector):return self.screen.locator(selector)
    def get_by_role(self,*names,**more):return self.screen.get_by_role(*names,**more)
    def get_by_text(self,text,**_):
        part=Part(self.screen,text);part.within_panel=True
        return part


class Cards(Part):
    def __init__(self,screen):super().__init__(screen,'cards','cards')
    def filter(self,has):
        # As in the browser: a label asked for from the panel has to hold the panel itself, which no card does.
        return Part(self.screen,'nothing') if getattr(has,'within_panel',False) else Card(self.screen,has.names[0])


class LateDrawingTests(unittest.TestCase):
    """The real overview draws the two cards first and their parts afterwards."""
    def seen(self,run,**at):
        clock=Clock();screen=Screen(clock,**at)
        with clocked(clock),patch.object(native,'assert_tenant'):return run(screen),screen,clock

    def test_parts_drawn_a_second_after_the_cards_are_waited_for(self):
        state,_,_=self.seen(lambda screen:native._ui_state(screen,inputs()))
        self.assertEqual(state,{'variant_present':False,'control_traffic':100,'active':False})

    def test_an_inactive_split_drawn_late_is_read_as_inactive(self):
        late={'VARIATION Create variation':None,'VARIATION Edit':2,'Slider Handle':3,'Start split test':4,'Almost there!':5}
        state,_,_=self.seen(lambda screen:native._ui_state(screen,inputs()),**late)
        self.assertEqual(state,{'variant_present':True,'control_traffic':100,'active':False})

    def test_the_page_number_is_read_from_the_address_the_edit_click_leads_to(self):
        def run(screen):return native._page_id(screen,inputs(),native._overview(screen,inputs())[1])
        self.assertEqual(self.seen(run)[0],'CONTROL')

    def test_the_choices_a_click_opens_are_waited_for_and_one_copy_is_made(self):
        _,screen,_=self.seen(lambda screen:native._create(screen,inputs()))
        self.assertTrue(screen.at['made'])

    def test_a_copy_unseen_until_the_screen_is_loaded_again_is_found_without_a_second_create(self):
        clock=Clock();screen=Screen(clock);made=[]
        def clicked(name,was=screen.clicked):
            was(name)
            if name=='VARIATION Duplicate Control Page':made.append(name);screen.at['VARIATION Edit']=None
        screen.clicked=clicked
        screen.reload=lambda **_:screen.at.update({'VARIATION Edit':clock.t+1})
        with clocked(clock),patch.object(native,'assert_tenant'):native._create(screen,inputs())
        self.assertEqual(1,len(made))

    def test_a_page_not_published_as_it_is_saved_is_neither_copied_nor_given_visitors(self):
        for shown,published in (('Last saved Dec 24\nhttps://example.com/a\n• Live\nPublish',True),
                                ('Last saved Dec 24\nhttps://example.com/a\nPublish\nGo Live Now',False)):
            frame=Mock();frame.locator.return_value.inner_text.return_value=shown
            for words in (native.A_NOT_PUBLIC,native.B_NOT_PUBLIC):
                run=lambda screen:native._page_id(screen,inputs(),native._overview(screen,inputs())[1],words)
                with self.subTest(shown=shown,words=words),patch.object(native,'page_builder_ready',return_value=frame):
                    if published:self.assertEqual('CONTROL',self.seen(run)[0])
                    else:
                        with self.assertRaisesRegex(Stop,'press the blue Publish button'):self.seen(run)
        none={'variant_present':False,'control_page_id':'CONTROL','variant_page_id':None,'control_traffic':100,'active':False}
        start=inputs();start.update(expected_variant_id='VARIANT',allow_creation=False,active=True,control_traffic=50,traffic_change_authorized=True)
        for data,before,words in ((inputs(),none,native.A_NOT_PUBLIC),(start,inventory(100,False),native.B_NOT_PUBLIC)):
            with self.subTest(words=words),patch.object(native,'read_inventory',return_value=before), \
                 patch.object(native,'_overview',return_value=('panel','A','B')), \
                 patch.object(native,'_create') as create,patch.object(native,'_allocate') as allocate, \
                 patch.object(native,'_page_id',side_effect=Stop('not public')) as asked,self.assertRaisesRegex(Stop,'not public'):
                native.configure(Mock(),job(data)['steps'][0])
            self.assertEqual(('A' if words==native.A_NOT_PUBLIC else 'B',words),asked.call_args.args[2:])
            create.assert_not_called();allocate.assert_not_called()

    def test_a_missing_domain_and_a_part_that_never_comes_still_stop(self):
        never='https://example.com/approved'
        for at,words in (({never:None,native.MISSING_DOMAIN:2},'domain prerequisite is missing'),
                         ({never:None},'step URL differs'),({'CONTROL Edit':None},'control Edit is missing'),
                         ({'VARIATION Create variation':None},'presence is not authoritative')):
            with self.subTest(words=words),self.assertRaisesRegex(Stop,words):
                self.seen(lambda screen:native._ui_state(screen,inputs()),**at)


if __name__=='__main__':unittest.main()
