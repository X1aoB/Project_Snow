"""The signed day can roll over before an Android worker wakes up."""
from tests.browser.test_phone_letter_worker import prepared


def test_phone_refreshes_world_without_generation_and_only_under_the_writer_lock(visitor, site):
    me, _ = prepared(visitor)
    seen = []

    def resolve(route):
        body = route.request.post_data_json
        seen.append(sorted(body))
        route.continue_()

    me.page.route("**/public/v1/presence/resolve", resolve)
    spent = len(site.spent)
    assert me.run("""const data=host.state, worker=host.phoneLetters, held=data.writerOwned;
        try {
            data.worldPackage='';
            data.writerOwned=false;
            if(await worker.refreshDay()) return false;
            data.writerOwned=held;
            if(!await worker.refreshDay() || !worker.current())return false;
            const token=data.worldPackage;
            return !!token && (await host.storeGet('app_state','world')).statePackage===token
              && await worker.refreshDay() && token===data.worldPackage;
        } finally { data.writerOwned=held; }""")
    assert seen == [["character_id", "request_id", "state_package"]]
    assert len(site.spent) == spent
