<template>
  <section class="page ev-page" data-module="evidence_volume">
    <header class="page-head">
      <div>
        <h2>跨期公报证据卷</h2>
        <p class="page-desc">
          2025 长江流域水资源公报 ↔ 首卷 {{ volume?.卷号 ?? 'EV-2025-W1-001' }}：
          导出实际采用的 W1 三条观测与采纳回执、下载年度公报依据；
          归期员确认 W1 迟报、原下载人凭首卷号重试、立项办另一人以同一迟报试办补卷，
          最终在地下水监测凭回执核对承接归属。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="ev-refresh" type="button" :disabled="busy !== ''" @click="reload">
          刷新台账
        </button>
        <button class="btn primary" data-testid="ev-export-obs" type="button"
          @click="safeDownload(() => evidenceApi.exportObservations(FIRST_VOLUME), '观测CSV')">
          导出采用观测
        </button>
        <button class="btn" data-testid="ev-export-rcpt" type="button"
          @click="safeDownload(() => evidenceApi.exportReceipts(FIRST_VOLUME), '回执CSV')">
          导出采纳回执
        </button>
      </div>
    </header>

    <p v-if="notice" class="ev-notice" :class="notice.ok ? 'ev-notice-ok' : 'ev-notice-err'"
       role="status" data-testid="ev-notice">
      {{ notice.text }}
    </p>

    <!-- 关键态势卡片 -->
    <div class="stat-row ev-stat-row">
      <article class="stat-card">
        <span class="stat-label">首卷号 / 状态</span>
        <strong class="stat-value ev-code">{{ FIRST_VOLUME }}</strong>
        <span class="badge" :class="tone(volume?.status)">{{ volume?.status ?? '加载中' }}</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">2025公报实际采用（W1）</span>
        <strong class="stat-value">3 条</strong>
        <span class="ev-sub">OBS-W1-01/02/03 · 回执 HS-W1-01/02/03</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">W1 归期复核 {{ REVIEW_NO }}</span>
        <strong class="stat-value">{{ review?.status ?? '—' }}</strong>
        <span class="ev-sub">归期员 {{ review?.确认人 || CLERK }} · 可办理 {{ review?.可办理 ? '是' : '否' }}</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">W2 批次</span>
        <strong class="stat-value ev-warn">待确认</strong>
        <span class="ev-sub">未入正式公报证据卷</span>
      </article>
      <article class="stat-card">
        <span class="stat-label">W1 迟报承接方</span>
        <strong class="stat-value ev-code">{{ winnerShort }}</strong>
        <span class="ev-sub">回执核对结论实时判定</span>
      </article>
    </div>

    <!-- 不变量 -->
    <div class="ev-invariants" data-testid="ev-invariants">
      <span v-for="item in invariantList" :key="item.label" class="ev-inv"
            :class="item.value ? 'ev-inv-ok' : 'ev-inv-no'">
        {{ item.value ? '✓' : '…' }} {{ item.label }}
      </span>
    </div>

    <!-- ① 首卷批准与下载 -->
    <section class="ev-card">
      <div class="ev-card-head">
        <h3>① 首卷批准与证据包下载（原下载人：{{ COMPILER }}）</h3>
        <div class="ev-inline-form">
          <label>批准人
            <input v-model="approveOperator" data-testid="ev-approver" />
          </label>
          <button class="btn primary" data-testid="ev-approve" type="button"
                  :disabled="busy === 'approve' || volume?.status === '已批准'"
                  @click="approveVolume">
            {{ volume?.status === '已批准' ? '首卷已批准' : (busy === 'approve' ? '批准中…' : '批准首卷') }}
          </button>
        </div>
      </div>
      <p class="ev-meta" v-if="volume">
        {{ volume.名称 }}｜{{ volume.年度公报依据 }}｜审批：{{ volume.审批人 || '—' }}
        {{ volume.批准时间 ? '（' + volume.批准时间 + '）' : '' }}
        <template v-if="volume.包sha256">｜包 sha256：<code>{{ volume.包sha256.slice(0, 20) }}…</code></template>
      </p>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>请求号</th><th>首卷号</th><th>请求人</th><th>状态</th>
              <th>进度/重试</th><th>错误与断点</th><th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in downloads" :key="row.id" :data-testid="`ev-dl-row-${row.id}`">
              <td>{{ row.请求号 }}</td>
              <td class="ev-code">{{ row.卷号 }}</td>
              <td>{{ row.请求人 }}（{{ row.请求人角色 }}）</td>
              <td><span class="badge" :class="tone(row.status)">{{ row.status }}</span></td>
              <td>{{ row.中断进度 || (row.status === '已完成' ? '100%' : '—') }}｜重试 {{ row.重试次数 ?? 0 }} 次</td>
              <td class="ev-wrap">{{ row.错误信息 || '尚未中断' }}</td>
              <td class="row-actions">
                <button class="link" :data-testid="`ev-interrupt-${row.id}`" type="button"
                        :disabled="busy === 'interrupt' || row.status === '已完成'"
                        @click="interrupt(row)">模拟半途断开</button>
                <button class="link" :data-testid="`ev-retry-${row.id}`" type="button"
                        :disabled="busy === 'retry-row' || row.status === '已完成'"
                        @click="retryRow(row)">重试本请求</button>
                <button class="link" :data-testid="`ev-download-${row.id}`" type="button"
                        :disabled="row.status !== '已完成'"
                        @click="safeDownload(() => evidenceApi.downloadFirstPackage(row.id), '首卷完整包.zip')">
                  下载完整包
                </button>
                <button class="link" v-if="row.断点文件" type="button"
                        @click="safeDownload(() => evidenceApi.downloadPartial(row.id), '断点.partial.zip')">
                  取断点文件
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="ev-retry-bar">
        <label>凭首卷号重试
          <input v-model="retryVolumeNo" data-testid="ev-retry-volume-no" class="ev-code" />
        </label>
        <label>原下载人
          <input v-model="retryOperator" data-testid="ev-retry-operator" />
        </label>
        <button class="btn primary" data-testid="ev-retry-by-volume" type="button"
                :disabled="busy === 'retry-volume'" @click="retryByVolume">
          {{ busy === 'retry-volume' ? '重试中…' : '原下载人凭首卷号重试' }}
        </button>
        <span class="ev-hint">非原下载人显式重试将被身份规则拒绝。</span>
      </div>
    </section>

    <!-- ② 归期复核 -->
    <section class="ev-card">
      <div class="ev-card-head">
        <h3>② 归期员确认 W1 迟报（地下水监测凭卷宗回执办理）</h3>
        <div class="ev-inline-form">
          <label>归期员
            <input v-model="confirmOperator" data-testid="ev-confirm-operator" />
          </label>
          <button class="btn primary" data-testid="ev-confirm-review" type="button"
                  :disabled="busy === 'confirm' || review?.status === '已确认'"
                  @click="confirmReview">
            {{ review?.status === '已确认' ? 'W1 迟报已确认' : (busy === 'confirm' ? '确认中…' : '确认 W1 迟报') }}
          </button>
        </div>
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>复核号</th><th>迟报编号</th><th>批次</th><th>提交人</th>
              <th>状态</th><th>确认人/时间</th><th>复核结论</th></tr>
          </thead>
          <tbody>
            <tr v-for="r in reviews" :key="r.id" :data-testid="`ev-review-${r.id}`">
              <td class="ev-code">{{ r.复核号 }}</td>
              <td class="ev-code">{{ r.迟报编号 }}</td>
              <td>{{ r.批次 }}</td>
              <td>{{ r.提交人 }}</td>
              <td><span class="badge" :class="tone(r.status)">{{ r.status }}</span></td>
              <td>{{ r.确认人 || '—' }}<br /><span class="ev-muted">{{ r.确认时间 || '' }}</span></td>
              <td class="ev-wrap">{{ r.复核结论 || r.待办说明 }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <h4 class="ev-subhead">观测采纳回执分类（确认后区分「原公报已采用」与「供后续勘误」）</h4>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>回执编号</th><th>观测编号</th><th>批次</th><th>卷号</th>
              <th>采纳结论</th><th>回执状态</th><th>出具方</th></tr>
          </thead>
          <tbody>
            <tr v-for="rc in receipts" :key="rc.id" :data-testid="`ev-receipt-${rc.id}`">
              <td class="ev-code">{{ rc.回执编号 }}</td>
              <td class="ev-code">{{ rc.观测编号 }}</td>
              <td>{{ rc.批次 }}</td>
              <td class="ev-code">{{ rc.卷号 || '（待补卷）' }}</td>
              <td><span class="badge" :class="tone(rc.采纳结论)">{{ rc.采纳结论 }}</span></td>
              <td>{{ rc.status }}</td>
              <td>{{ rc.出具方 }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- ③ 补卷立项 -->
    <section class="ev-card">
      <div class="ev-card-head">
        <h3>③ 立项办补卷试办（另一人以同一 W1 迟报办理）</h3>
      </div>
      <form class="ev-form" data-testid="ev-supplement-form" @submit.prevent="submitSupplement">
        <label>关联迟报编号
          <input v-model="supplementForm.关联迟报编号" data-testid="ev-supp-late-no" class="ev-code" />
        </label>
        <label>申请人（另一人）
          <input v-model="supplementForm.申请人" data-testid="ev-supp-applicant" />
        </label>
        <label>角色/单位
          <input v-model="supplementForm.申请人角色" data-testid="ev-supp-role" />
        </label>
        <button class="btn primary" data-testid="ev-supplement-submit" type="submit"
                :disabled="busy === 'supplement'">
          {{ busy === 'supplement' ? '办理中…' : '以同一迟报试办补卷' }}
        </button>
      </form>
      <p class="ev-hint">规则：归期复核未确认时试办退回；确认后受理并由补卷唯一承接该迟报，
        同一迟报重复立项将被拒绝。</p>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>申请号</th><th>补卷号</th><th>关联迟报</th><th>申请人</th>
              <th>状态</th><th>承接迟报</th><th>结论/退回原因</th><th>补卷包</th></tr>
          </thead>
          <tbody>
            <tr v-for="s in supplements" :key="s.id" :data-testid="`ev-supp-${s.id}`">
              <td class="ev-code">{{ s.申请号 }}</td>
              <td class="ev-code">{{ s.补卷号 || '—' }}</td>
              <td class="ev-code">{{ s.关联迟报编号 }}</td>
              <td>{{ s.申请人 }}<br /><span class="ev-muted">{{ s.申请人角色 }}</span></td>
              <td><span class="badge" :class="tone(s.status)">{{ s.status }}</span></td>
              <td>{{ s.承接迟报 ? '是' : '否' }}</td>
              <td class="ev-wrap">{{ s.受理结论 || s.退回原因 }}</td>
              <td>
                <button v-if="s.status === '已受理'" class="link" type="button"
                        data-testid="ev-download-supp"
                        @click="safeDownload(() => evidenceApi.downloadSupplement(s.id, s.补卷号), `${s.补卷号}.zip`)">
                  下载补卷包
                </button>
                <span v-else class="ev-muted">—</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- ④ 地下水回执核对 -->
    <section class="ev-card">
      <div class="ev-card-head">
        <h3>④ 地下水监测 · 回执核对：首卷重试 vs 补卷，谁承接 W1 迟报？</h3>
        <div class="ev-inline-form">
          <label>迟报编号
            <input v-model="lateNo" data-testid="ev-check-late-no" class="ev-code" />
          </label>
          <button class="btn primary" data-testid="ev-receipt-check" type="button"
                  :disabled="busy === 'check'" @click="loadReceiptCheck">
            {{ busy === 'check' ? '核对中…' : '办理回执核对' }}
          </button>
          <button class="btn" data-testid="ev-crosscheck" type="button"
                  :disabled="busy === 'cross'" @click="loadCrosscheck">
            与地下水监测后续核对
          </button>
        </div>
      </div>

      <div v-if="receiptCheck" class="ev-verdict" data-testid="ev-verdict">
        <strong>承接判定：{{ receiptCheck.承接判定.承接方 }}</strong>
        <p>{{ receiptCheck.承接判定.判定结论 }}</p>
        <div class="ev-channel-grid">
          <article v-for="ch in receiptCheck.渠道核对" :key="ch.渠道" class="ev-channel"
                   :class="ch.承接迟报 ? 'ev-channel-win' : 'ev-channel-other'">
            <h4>{{ ch.渠道 }}
              <span class="badge" :class="ch.承接迟报 ? 'ok' : 'muted'">
                {{ ch.承接迟报 ? '负责承接迟报' : '不承接迟报' }}
              </span>
            </h4>
            <dl>
              <dt>号码/经办人</dt>
              <dd>
                <template v-if="ch.渠道 === '首卷重试'">
                  {{ ch.卷号 }}｜请求 {{ ch.请求号 }}｜{{ ch.原下载人 }}｜{{ ch.请求状态 }}｜重试 {{ ch.重试次数 }} 次
                </template>
                <template v-else>
                  {{ ch.补卷号 || '（未受理）' }}｜{{ ch.申请人 || '—' }}｜{{ ch.状态 }}
                </template>
              </dd>
              <dt>职责</dt><dd>{{ ch.职责 }}</dd>
              <dt>判定理由</dt><dd>{{ ch.判定理由 }}</dd>
            </dl>
          </article>
        </div>
        <h4 class="ev-subhead">原公报三条采用事实（仍可核验）</h4>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>观测编号</th><th>监测井</th><th>要素/值</th><th>观测日期</th>
                <th>采纳回执</th><th>所在卷</th><th>结论</th></tr>
            </thead>
            <tbody>
              <tr v-for="f in receiptCheck.原公报三条采用事实" :key="f.观测编号"
                  data-testid="ev-adopted-fact">
                <td class="ev-code">{{ f.观测编号 }}</td>
                <td>{{ f.监测井号 }}</td>
                <td>{{ f.观测要素 }} {{ f.观测值 }}</td>
                <td>{{ f.观测日期 }}</td>
                <td class="ev-code">{{ f.采纳回执 }}</td>
                <td class="ev-code">{{ f.所在卷号 }}</td>
                <td><span class="badge ok">{{ f.采纳结论 }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="ev-w2warn" v-if="receiptCheck.W2状态">
          ⚠ W2（{{ receiptCheck.W2状态.观测.join('、') }}）状态：{{ receiptCheck.W2状态.确认状态 }}；
          是否入卷：{{ receiptCheck.W2状态.是否入卷 ? '是' : '否' }}。{{ receiptCheck.W2状态.说明 }}
        </p>
      </div>
      <p v-else class="ev-hint">点击「办理回执核对」获取承接判定与三条采用事实的实时核验。</p>

      <div v-if="crosscheck" class="ev-cross" data-testid="ev-cross-panel">
        <h4 class="ev-subhead">卷宗观测 × 地下水监测档案（按监测井号核对后续记录）</h4>
        <p class="ev-meta">
          已入卷·原公报采用 {{ crosscheck.summary.已入卷_原公报采用 }} 条｜
          W1 迟到 {{ crosscheck.summary.W1迟到 }} 条｜
          W2 待确认未入卷 {{ crosscheck.summary.W2待确认未入卷 }} 条｜
          关联到地下水监测档案 {{ crosscheck.summary.关联到地下水监测档案的观测数 }}/{{ crosscheck.items.length }}
        </p>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>卷宗观测</th><th>批次/井号</th><th>卷宗结论/入卷</th>
                <th>核对分类</th><th>地下水监测后续记录</th></tr>
            </thead>
            <tbody>
              <tr v-for="it in crosscheck.items" :key="it.观测编号">
                <td class="ev-code">{{ it.观测编号 }}<br /><span class="ev-muted">{{ it.卷宗观测.观测要素 }} {{ it.卷宗观测.观测值 }} · {{ it.卷宗观测.观测日期 }}</span></td>
                <td>{{ it.批次 }}<br /><span class="ev-code">{{ it.监测井号 }}</span></td>
                <td>{{ it.卷宗观测.采用结论 }}<br /><span class="ev-muted">{{ it.卷宗观测.入卷状态 }} {{ it.卷宗观测.所属卷号 }}</span></td>
                <td><span class="badge" :class="tone(it.核对分类)">{{ it.核对分类 }}</span></td>
                <td class="ev-wrap">
                  <span v-for="g in it.地下水监测后续记录" :key="g.id" class="ev-gw">
                    {{ g.监测日期 }} {{ g.地下水埋深 }}（{{ g.status }}，{{ g.监测人 }}）
                  </span>
                  <span v-if="!it.地下水监测后续记录.length" class="ev-muted">无同井档案</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- ⑤ 对应查验 + 审计 -->
    <section class="ev-card">
      <div class="ev-card-head">
        <h3>⑤ 年度公报与证据卷号码再次对应查验</h3>
        <div class="ev-inline-form">
          <label>年份 <input v-model="corrYear" data-testid="ev-corr-year" /></label>
          <label>范围 <input v-model="corrScope" data-testid="ev-corr-scope" /></label>
          <button class="btn" data-testid="ev-correspondence" type="button"
                  :disabled="busy === 'corr'" @click="loadCorrespondence(false)">查询对应</button>
          <button class="btn primary" data-testid="ev-correspondence-verify" type="button"
                  :disabled="busy === 'corr'" @click="loadCorrespondence(true)">再次查验并留痕</button>
        </div>
      </div>
      <div v-if="correspondence" data-testid="ev-corr-panel">
        <p class="ev-verdict-line">
          <span class="badge" :class="correspondence.对应一致 ? 'ok' : 'bad'">
            {{ correspondence.对应一致 ? '对应一致' : '不一致' }}
          </span>
          {{ correspondence.查验结论 }}
        </p>
        <div class="ev-cor-grid">
          <div>
            <h4 class="ev-subhead">年度公报</h4>
            <table class="data-table">
              <tbody>
                <tr v-for="b in correspondence.年度公报" :key="b.id">
                  <th>{{ b.公报年份 }} {{ b.公报范围 }}</th>
                  <td>{{ b.status }}｜编制人 {{ b.编制人 }}｜{{ b.编制日期 }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div>
            <h4 class="ev-subhead">证据卷 / 下载 / 补卷号码链</h4>
            <table class="data-table">
              <tbody>
                <tr v-for="v in correspondence.证据卷" :key="v.卷号">
                  <th class="ev-code">{{ v.卷号 }}（{{ v.卷别 }}）</th>
                  <td>{{ v.状态 }}｜审批 {{ v.审批人 || '—' }}</td>
                </tr>
                <tr v-for="d in correspondence.下载记录" :key="d.请求号">
                  <th class="ev-code">{{ d.请求号 }}</th>
                  <td>{{ d.请求人 }}｜{{ d.状态 }}｜重试 {{ d.重试次数 }} 次</td>
                </tr>
                <tr v-for="s in correspondence.补卷记录" :key="s.申请号">
                  <th class="ev-code">{{ s.补卷号 || s.申请号 }}</th>
                  <td>{{ s.申请人 }}｜{{ s.状态 }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </section>

    <section class="ev-card">
      <div class="ev-card-head"><h3>审计轨迹（号码动作留痕）</h3></div>
      <ol class="ev-timeline" data-testid="ev-audit">
        <li v-for="e in [...audit].reverse()" :key="e.id">
          <span class="ev-t-time">{{ e.时间 }}</span>
          <span class="ev-t-action">{{ e.动作 }}</span>
          <span class="ev-t-who">{{ e.操作人 }} · {{ e.对象号 }}</span>
          <span class="badge" :class="tone(e.结果)">{{ e.结果 }}</span>
          <span class="ev-t-detail">{{ e.说明 }}</span>
        </li>
      </ol>
    </section>

    <footer class="page-foot">
      <span>跨期公报证据卷工作流 · 数据由 FastAPI 领域服务持久化</span>
      <span v-if="errorMessage" class="error-text" data-testid="ev-error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { evidenceApi } from '@/api/evidence'

const FIRST_VOLUME = 'EV-2025-W1-001'
const REVIEW_NO = 'GR-2025-W1-01'
const COMPILER = '张长江'
const CLERK = '秦归期'

const state = ref<any>(null)
const receiptCheck = ref<any>(null)
const crosscheck = ref<any>(null)
const correspondence = ref<any>(null)
const notice = ref<{ ok: boolean; text: string } | null>(null)
const errorMessage = ref('')
const busy = ref('')

const approveOperator = ref('沈卷审')
const confirmOperator = ref(CLERK)
const retryOperator = ref(COMPILER)
const retryVolumeNo = ref(FIRST_VOLUME)
const lateNo = ref('LATE-W1-001')
const corrYear = ref('2025')
const corrScope = ref('长江流域')
const supplementForm = ref<Record<string, string>>({
  关联迟报编号: 'LATE-W1-001',
  申请人: '何立',
  申请人角色: '立项办补卷经办人（另一人）',
})

const volume = computed<any>(() => state.value?.volumes?.[0] ?? null)
const reviews = computed<any[]>(() => state.value?.reviews ?? [])
const review = computed<any>(() => reviews.value[0] ?? null)
const downloads = computed<any[]>(() => state.value?.downloads ?? [])
const supplements = computed<any[]>(() => state.value?.supplements ?? [])
const receipts = computed<any[]>(() => state.value?.receipts ?? [])
const audit = computed<any[]>(() => state.value?.audit ?? [])

const winnerShort = computed(() => {
  const accepted = supplements.value.find((s) => s.status === '已受理')
  if (accepted) return accepted.补卷号
  if (review.value?.status === '已确认') return '待补卷受理'
  return '待归期确认'
})

const invariantList = computed(() => {
  const inv = state.value?.invariants ?? {}
  return [
    { label: '原公报三条采用事实可核验', value: !!inv['原公报三条采用事实仍可核验'] },
    { label: '首卷仅含 W1 三条', value: !!inv['首卷始终只含W1三条采用观测'] },
    { label: 'W2 未入卷', value: !!inv['W2未入卷'] },
    { label: 'W1 归期复核已确认', value: !!inv['W1归期复核已确认'] },
    { label: '初始保留一项可办理复核', value: !!inv['W1归期复核初始保留一项可办理'] },
  ]
})

function tone(status: string | undefined | null): string {
  const s = String(status ?? '')
  if (/已批准|已完成|已确认|已受理|原公报已采用|已出具|正常|对应一致|承接/.test(s)) return 'ok'
  if (/中断|退回|拒绝|异常|下降|上升|失败|不一致/.test(s)) return 'bad'
  if (/待|复核中|进行|下载中|试办/.test(s)) return 'warn'
  return 'muted'
}

function showNotice(ok: boolean, text: string) {
  notice.value = { ok, text }
  if (!ok) errorMessage.value = text
  else errorMessage.value = ''
}

async function reload() {
  errorMessage.value = ''
  try {
    state.value = await evidenceApi.state()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '台账读取失败'
  }
}

async function runAction(key: string, fn: () => Promise<any>, successPrefix: string) {
  busy.value = key
  notice.value = null
  try {
    const result = await fn()
    if (result && result.ok === false) {
      showNotice(false, result.message || '操作被业务规则拒绝')
    } else {
      showNotice(true, `${successPrefix}：${result?.message ?? '已完成'}`)
    }
  } catch (error) {
    showNotice(false, error instanceof Error ? error.message : '操作失败')
  } finally {
    busy.value = ''
    await reload()
  }
}

function approveVolume() {
  void runAction('approve', () => evidenceApi.approveVolume(volume.value?.卷号 ?? FIRST_VOLUME, approveOperator.value),
    '首卷批准')
}

function interrupt(row: any) {
  void runAction('interrupt', () => evidenceApi.interrupt(row.id, 0.5, retryOperator.value),
    '模拟下载中断')
}

function retryRow(row: any) {
  void runAction('retry-row', () => evidenceApi.retryRequest(row.id, retryOperator.value),
    '重试下载')
}

function retryByVolume() {
  void runAction('retry-volume',
    () => evidenceApi.retryByVolume(retryVolumeNo.value.trim(), retryOperator.value.trim()),
    '凭首卷号重试')
}

function confirmReview() {
  void runAction('confirm', () => evidenceApi.confirmReview(review.value?.id ?? REVIEW_NO, confirmOperator.value),
    '归期复核')
}

function submitSupplement() {
  const payload: Record<string, string> = {}
  for (const [key, value] of Object.entries(supplementForm.value)) {
    if (String(value).trim()) payload[key] = String(value).trim()
  }
  void runAction('supplement', () => evidenceApi.applySupplement(payload), '补卷试办')
}

async function loadReceiptCheck() {
  busy.value = 'check'
  try {
    receiptCheck.value = await evidenceApi.receiptCheck(lateNo.value.trim())
    showNotice(true, '回执核对完成：已给出首卷重试与补卷的承接判定')
  } catch (error) {
    showNotice(false, error instanceof Error ? error.message : '回执核对失败')
  } finally {
    busy.value = ''
  }
}

async function loadCrosscheck() {
  busy.value = 'cross'
  try {
    crosscheck.value = await evidenceApi.crosscheck()
    showNotice(true, '地下水监测跨模块核对完成')
  } catch (error) {
    showNotice(false, error instanceof Error ? error.message : '跨模块核对失败')
  } finally {
    busy.value = ''
  }
}

async function loadCorrespondence(verify: boolean) {
  busy.value = 'corr'
  try {
    correspondence.value = verify
      ? await evidenceApi.verifyCorrespondence(COMPILER)
      : await evidenceApi.correspondence(corrYear.value.trim(), corrScope.value.trim())
    showNotice(true, correspondence.value?.查验结论 ?? '对应查验完成')
  } catch (error) {
    showNotice(false, error instanceof Error ? error.message : '对应查验失败')
  } finally {
    busy.value = ''
    await reload()
  }
}

async function safeDownload(fn: () => Promise<void>, label: string) {
  try {
    await fn()
    showNotice(true, `${label}已开始下载`)
  } catch (error) {
    showNotice(false, error instanceof Error ? error.message : '下载失败')
  }
}

onMounted(reload)
</script>

<style scoped>
.ev-page { max-width: 1320px; }
.ev-code { font-family: 'IBM Plex Mono', ui-monospace, monospace; font-size: 12.5px; white-space: nowrap; }
.ev-sub { display: block; color: var(--muted); font-size: 12px; margin-top: 6px; line-height: 1.5; }
.ev-warn { color: #b45309; }
.ev-muted { color: var(--muted); font-size: 12px; }
.ev-wrap { min-width: 180px; max-width: 360px; line-height: 1.5; }
.ev-notice { padding: 10px 14px; border-radius: 8px; font-size: 13px; margin: 8px 0 14px; border: 1px solid; }
.ev-notice-ok { background: #ecfdf3; border-color: #abefc6; color: #067647; }
.ev-notice-err { background: #fef3f2; border-color: #fecdca; color: #b42318; }
.ev-stat-row { margin-bottom: 10px; }
.ev-invariants { display: flex; flex-wrap: wrap; gap: 8px; margin: 6px 0 18px; }
.ev-inv { font-size: 12.5px; padding: 5px 10px; border-radius: 999px; border: 1px solid var(--border); background: #fff; }
.ev-inv-ok { color: #067647; border-color: #abefc6; background: #ecfdf3; }
.ev-inv-no { color: #92400e; border-color: #fde68a; background: #fffbeb; }
.ev-card { background: transparent; margin-bottom: 22px; }
.ev-card-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.ev-card-head h3 { font-size: 17px; margin: 0; color: #193e33; }
.ev-subhead { font-size: 14px; margin: 16px 0 8px; color: #344e40; }
.ev-meta { font-size: 12.5px; color: var(--muted); line-height: 1.7; margin: 6px 0 10px; }
.ev-inline-form, .ev-form, .ev-retry-bar { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; }
.ev-inline-form label, .ev-form label, .ev-retry-bar label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.ev-inline-form input, .ev-form input, .ev-retry-bar input { padding: 7px 9px; border: 1px solid #9eafa4; border-radius: 6px; font: inherit; min-width: 150px; }
.ev-form { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px; margin-bottom: 10px; }
.ev-retry-bar { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-top: 12px; }
.ev-hint { font-size: 12.5px; color: var(--muted); line-height: 1.6; margin: 8px 0; }
.badge { display: inline-block; padding: 2px 9px; border-radius: 999px; font-size: 12px; white-space: nowrap; border: 1px solid transparent; }
.badge.ok { background: #ecfdf3; color: #067647; border-color: #abefc6; }
.badge.warn { background: #fffbeb; color: #b45309; border-color: #fde68a; }
.badge.bad { background: #fef3f2; color: #b42318; border-color: #fecdca; }
.badge.muted { background: #f1f5f9; color: #475569; border-color: #e2e8f0; }
.ev-verdict { background: #fff; border: 1px solid var(--border); border-left: 5px solid #175849; border-radius: 10px; padding: 16px; }
.ev-verdict > strong { font-size: 16px; color: #14433a; }
.ev-verdict > p { font-size: 13.5px; line-height: 1.7; margin: 8px 0 12px; }
.ev-channel-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.ev-channel { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; background: #fafbfc; }
.ev-channel-win { border-color: #7cc7a4; background: #f0faf4; }
.ev-channel-other { opacity: 0.92; }
.ev-channel h4 { margin: 0 0 8px; display: flex; align-items: center; gap: 8px; font-size: 14px; }
.ev-channel dl { margin: 0; display: grid; grid-template-columns: 72px 1fr; gap: 4px 8px; font-size: 12.5px; }
.ev-channel dt { color: var(--muted); }
.ev-channel dd { margin: 0; line-height: 1.6; }
.ev-w2warn { background: #fffbeb; border: 1px solid #fde68a; color: #92400e; border-radius: 8px; padding: 10px 12px; font-size: 13px; line-height: 1.7; margin-top: 12px; }
.ev-cross { margin-top: 14px; }
.ev-gw { display: inline-block; margin: 0 8px 4px 0; padding: 2px 8px; background: #eef4f0; border-radius: 6px; font-size: 12px; white-space: nowrap; }
.ev-verdict-line { font-size: 13.5px; line-height: 1.7; }
.ev-cor-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 14px; }
.ev-cor-grid .data-table th { width: 42%; }
.ev-timeline { list-style: none; margin: 0; padding: 0; background: #fff; border: 1px solid var(--border); border-radius: 10px; }
.ev-timeline li { display: grid; grid-template-columns: 150px 150px 220px auto 1fr; gap: 10px; align-items: center; padding: 10px 14px; border-bottom: 1px solid #eef2f0; font-size: 12.5px; }
.ev-timeline li:last-child { border-bottom: 0; }
.ev-t-time { color: var(--muted); font-family: ui-monospace, monospace; }
.ev-t-action { font-weight: 700; color: #193e33; }
.ev-t-who { color: #475569; }
.ev-t-detail { color: #50665e; line-height: 1.5; }
@media (max-width: 900px) {
  .ev-timeline li { grid-template-columns: 1fr; gap: 4px; }
  .ev-cor-grid { grid-template-columns: 1fr; }
}
</style>
