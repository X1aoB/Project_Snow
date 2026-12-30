"""A running hidden desktop window can read already-paid mail without cloud history."""
from tests.browser.site import LIFU
from tests.browser.test_account_letters import item, recipient


def test_hidden_web_mail_uses_only_the_inbox_and_the_existing_notification_gate(visitor, site):
    def desktop(**_):
        me = visitor(phone=False)
        me.page.add_init_script("""const realInterval = window.setInterval;
            window.setInterval = (call, ms, ...args) => {
              if (ms === 90000) { window.mailTick = call; return 0; }
              return realInterval(call, ms, ...args);
            };""")
        return me

    me = recipient(desktop)
    me.run("""await host.background.pull(true);
        window.calls = [];
        window.notes = [];
        window.Notification = class {
          static get permission() { return 'granted'; }
          constructor(title, options) { notes.push([title, options.body]); }
        };
        const prefs = host.state.featurePreferences;
        prefs.viewPreferences = {...prefs.viewPreferences, notify:true, quietHours:{enabled:false}};
        host.state.account = {...host.state.account, line:true};
        Object.defineProperty(document, 'hidden', { configurable:true, value:true });
        document.dispatchEvent(new Event('visibilitychange'));
        host.v2 = async (path, options = {}) => {
          calls.push([options.method || 'GET', path, options.headers?.['X-Snow-Record-Session'] === host.state.account.session_id]);
          return {items:[value], more:true, high_watermark:2};
        };
        mailTick(); mailTick();""", item(1))
    me.until("return (await host.storeGet('app_state', 'account_letter_cursor_v1'))?.after === 1")
    assert me.run("return calls") == [["GET", "/letters/inbox?after=0", True]]
    assert me.run("return host.unread(value)", LIFU) == 1
    assert me.run("return notes.length === 1 && !JSON.stringify(notes).includes('来信1')")
    me.run("""host.state.featurePreferences.viewPreferences.notify = false;
        const receive = host.v2;
        host.v2 = async (...args) => ({...await receive(...args), items:[value], more:false});
        mailTick();""", item(2))
    me.until("return (await host.storeGet('app_state', 'account_letter_cursor_v1'))?.after === 2")
    assert me.run("return calls[1]") == ["GET", "/letters/inbox?after=1", True]
    assert me.run("return host.unread(value)", LIFU) == 2
    assert me.run("return notes.length") == 1
    assert not site.spent
