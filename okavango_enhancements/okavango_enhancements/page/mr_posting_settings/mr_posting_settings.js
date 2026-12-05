frappe.pages["mr-posting-settings"].on_page_load = function (wrapper) {
    const page = frappe.ui.make_app_page({
        parent: wrapper,
        title: __("Material Request Posting Settings"),
        single_column: true
    });
    const prefix = "okavango_enhancements.automatic_material_issue.";
    const panel = $('<div class="p-4"></div>').appendTo(page.main);
    const label = $('<label class="checkbox"></label>').appendTo(panel);
    const checkbox = $('<input type="checkbox" disabled>').appendTo(label);
    label.append(document.createTextNode(" " + __("Enable automatic stock posting")));
    $("<p>").text(__("Requests approved while posting is paused must be processed manually.")).appendTo(panel);
    const status = $('<p role="status"></p>').appendTo(panel);
    let saved;
    let busy = false;

    function render(enabled) {
        saved = Boolean(enabled);
        checkbox.prop("checked", saved).prop("disabled", false);
        status.text(saved ? __("Automatic posting is enabled.") : __("Automatic posting is paused."));
        updateButton();
    }

    function updateButton() {
        button.prop("disabled", busy || saved === undefined || checkbox.prop("checked") === saved);
    }

    const button = page.set_primary_action(__("Save"), async function () {
        if (busy || saved === undefined) return;
        busy = true;
        checkbox.prop("disabled", true);
        updateButton();
        try {
            const result = await frappe.call({
                method: prefix + "set_posting_enabled",
                args: { enabled: checkbox.prop("checked") ? 1 : 0 }
            });
            render(result.message.enabled);
        } finally {
            busy = false;
            await wrapper.refreshPostingStatus();
        }
    });
    checkbox.on("change", updateButton);
    wrapper.refreshPostingStatus = async function () {
        if (busy) return;
        busy = true;
        saved = undefined;
        checkbox.prop("disabled", true);
        status.text(__("Reading live posting status…"));
        updateButton();
        try {
            const result = await frappe.call({ method: prefix + "get_feature_console_status" });
            render(result.message.enabled);
        } catch (error) {
            status.text(__("Could not read posting status. Reload this page to retry."));
            throw error;
        } finally {
            busy = false;
            updateButton();
        }
    };
};

frappe.pages["mr-posting-settings"].on_page_show = function (wrapper) {
    return wrapper.refreshPostingStatus();
};
