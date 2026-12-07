/* SPDX-License-Identifier: LGPL-3.0-or-later ; Copyright (c) 2026 Cledoo */
import { Message } from "@mail/core/common/message_model";
import { patch } from "@web/core/utils/patch";

// The same source tree runs on Odoo 18, 19 and 20, so feature-detect.
// Record fields are declared with fields.Attr (19, 20) or Record.attr (18),
// and the module that exports them moved in 20. A static import of a path
// that does not exist breaks the whole patch, so look the module up at run
// time: message_model depends on it, it is always loaded before this file.
const recordModule =
    odoo.loader.modules.get("@mail/core/common/record") ||
    odoo.loader.modules.get("@mail/model/export");
const attr = recordModule.fields
    ? recordModule.fields.Attr
    : recordModule.Record.attr;

patch(Message.prototype, {
    setup() {
        super.setup(...arguments);
        this.mcp_name = attr(false);
    },
});
