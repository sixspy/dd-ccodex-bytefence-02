import { recordLine, shortTime } from "./format.js";

export const OfficialRegistry = {
  props: {
    records: { type: Array, default: () => [] },
    stats: { type: Object, default: null },
    summary: { type: Object, default: null },
    leak: { type: Object, default: null },
  },
  methods: { recordLine, shortTime },
  template: `
    <section class="desk-panel">
      <header class="panel-head">
        <h2>正式记录册</h2>
        <p v-if="stats">共 {{ stats.record_total }} 条 · 在开会话 {{ stats.open_sessions }}</p>
      </header>
      <p v-if="leak" class="leak-line" :class="{ dirty: leak.dirty }">
        下溢脏记录探针：{{ leak.dirty ? '检出脏行（假绿）' : '正式册无下溢脏行' }}
        · 正式册 {{ leak.official_total }} 条 · 草稿牵连增行 {{ leak.draft_official_grew }}
      </p>
      <div class="stats-row" v-if="summary">
        <span>本席官方 {{ summary.official_count }}</span>
        <span>拒收 {{ summary.reject_count }}</span>
        <span>隔离 {{ summary.isolated_count }}</span>
        <span>通过率 {{ summary.ratio_ok }}%</span>
      </div>
      <table class="registry-table">
        <thead><tr><th>记录</th><th>会话</th><th>时间</th><th>摘要</th></tr></thead>
        <tbody>
          <tr v-for="r in records" :key="r.id">
            <td>{{ recordLine(r) }}</td>
            <td class="num">{{ r.session_code }}</td>
            <td>{{ shortTime(r.decoded_at) }}</td>
            <td>{{ r.body_preview }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!records.length" class="muted">正式册暂无记录</p>
    </section>
  `,
};