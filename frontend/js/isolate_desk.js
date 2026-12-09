import { bytesText, hexPreview, shortTime } from "./format.js";

export const IsolateDesk = {
  props: {
    drafts: { type: Array, default: () => [] },
    board: { type: Object, default: null },
    underflow: { type: Object, default: null },
  },
  emits: ["adjudicate"],
  methods: {
    bytesText,
    hexPreview,
    shortTime,
    canAdjudicate(draft) {
      const isUnderflow =
        draft.reason === "负长度或下溢长度" || (draft.reason_label || "").includes("下溢");
      return isUnderflow && draft.status === "quarantined";
    },
    emitAdjudicate(draft) {
      this.$emit("adjudicate", draft);
    },
  },
  template: `
    <section class="desk-panel">
      <header class="panel-head">
        <h2>隔离草稿台</h2>
        <p v-if="board">隔离合计 {{ board.total }} 条 · 已接纳完整帧 {{ board.accepted_frame_total }}</p>
      </header>
      <div class="underflow-board" v-if="underflow">
        <h3>下溢裁定面</h3>
        <p>
          下溢隔离合计 {{ underflow.total }} 条 ·
          <span class="tag">{{ underflow.status_text }}</span> ·
          正式册受本面牵连增行 {{ underflow.official_grew }}
        </p>
        <ul class="reason-board" v-if="underflow.by_status">
          <li v-for="item in underflow.by_status" :key="item.status">
            {{ item.status }} × {{ item.count }}
          </li>
        </ul>
        <p class="muted">{{ underflow.summary_note }}</p>
      </div>
      <ul class="reason-board" v-if="board && board.by_reason">
        <li v-for="item in board.by_reason" :key="item.reason">
          {{ item.label }} × {{ item.count }}
        </li>
      </ul>
      <table class="registry-table">
        <thead><tr><th>原因</th><th>会话</th><th>字节</th><th>状态</th><th>游标前/后</th><th>预览</th><th>时间</th><th>裁定</th></tr></thead>
        <tbody>
          <tr v-for="d in drafts" :key="d.id">
            <td>{{ d.reason_label || d.reason }}</td>
            <td class="num">
              {{ d.session_code }}<span v-if="d.repeat_count > 1"> ×{{ d.repeat_count }}</span>
            </td>
            <td>{{ bytesText(d.byte_len) }}</td>
            <td>
              {{ d.status_label }}<span v-if="d.accepted_frame"> · 已接纳</span>
            </td>
            <td class="num">{{ d.cursor_before ?? '—' }} / {{ d.cursor_after ?? '—' }}</td>
            <td class="num">{{ hexPreview(d.hex_preview, 40) }}</td>
            <td>{{ shortTime(d.isolated_at) }}</td>
            <td>
              <button v-if="canAdjudicate(d)" type="button" class="ghost" @click="emitAdjudicate(d)">
                裁定拒收
              </button>
              <span v-else class="muted">—</span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!drafts.length" class="muted">暂无隔离草稿</p>
    </section>
  `,
};
