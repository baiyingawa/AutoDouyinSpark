import { useCallback, useEffect, useRef, useState } from 'react';
import {
  AlertCircle, CheckCircle, Clock, Flame, Info, RefreshCw, Send, Sparkles, Users, X,
} from 'lucide-react';
import { useLocation, useNavigate } from 'react-router-dom';
import LoadingSpinner from '../components/LoadingSpinner';
import UpdateBanner from '../components/UpdateBanner';
import type { SparkStatusResult } from '../types/electron';

type Feedback = { tone: 'success' | 'warning' | 'error'; text: string };

const buttonStyle = 'inline-flex min-h-10 items-center justify-center gap-2 rounded-xl px-4 text-sm font-semibold transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-pink-300 disabled:opacity-50';

const dateLabel = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric', month: 'long', day: 'numeric', weekday: 'long',
});

const refreshTime = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit',
});

export default function DashboardPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [status, setStatus] = useState<SparkStatusResult | null>(null);
  const [busy, setBusy] = useState<'send' | 'refresh' | null>(null);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const [loading, setLoading] = useState(true);
  const [failedUsers, setFailedUsers] = useState<string[]>([]);
  const cookieDialog = useRef<HTMLDialogElement>(null);
  const handledRequest = useRef<string | null>(null);
  const running = useRef(false);

  const loadStatus = useCallback(async () => {
    try {
      const result = await window.electronAPI.sparkStatus();
      if (!result.success) throw new Error(result.error || '无法读取首页状态');
      setStatus(result);
      return result;
    } catch (error) {
      setFeedback({ tone: 'error', text: error instanceof Error ? error.message : String(error) });
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadStatus();
    const update = () => { void loadStatus(); };
    window.addEventListener('friends-changed', update);
    return () => window.removeEventListener('friends-changed', update);
  }, [loadStatus]);

  const runAction = useCallback(async (kind: 'send' | 'refresh', users?: string[]) => {
    if (running.current || users?.length === 0) return;
    running.current = true;
    setBusy(kind);
    setFeedback(null);
    if (kind === 'send') window.dispatchEvent(new CustomEvent('log-panel:auto-expand'));
    try {
      if (kind === 'send') {
        const result = await window.electronAPI.sparkSend(true, users);
        setFailedUsers(result.failedUsers || []);
        if (result.sentCount > 0) {
          const failed = result.failedUsers?.length ? `，失败 ${result.failedUsers.join('、')}` : '';
          setFeedback({
            tone: result.failCount ? 'warning' : 'success',
            text: `已发送给 ${result.sentCount} 位好友${failed}`,
          });
          window.dispatchEvent(new CustomEvent('log-panel:auto-collapse'));
        } else {
          setFeedback({ tone: 'error', text: result.error || '发送失败' });
        }
        await loadStatus();
      } else {
        const result = await window.electronAPI.sparkRefreshDays(true);
        if (!result.success) throw new Error(result.error || '无法读取火花天数');
        const latest = await loadStatus();
        if (latest) {
          const count = result.observedCount ?? 0;
          const total = latest.friendCount ?? count;
          setFeedback({
            tone: count < total ? 'warning' : 'success',
            text: count < total
              ? `读取到 ${count} / ${total} 位好友的火花天数，其余保留上次读数`
              : `已刷新 ${count} 位好友的火花天数`,
          });
        }
      }
    } catch (error) {
      setFeedback({ tone: 'error', text: error instanceof Error ? error.message : String(error) });
    } finally {
      setBusy(null);
      running.current = false;
    }
  }, [loadStatus]);

  useEffect(() => {
    const state = location.state as { forceSendTriggered?: boolean; forceSendUsers?: string[] } | null;
    if (!state?.forceSendTriggered || handledRequest.current === location.key) return;
    handledRequest.current = location.key;
    navigate('/', { replace: true });
    if (state.forceSendUsers?.length) void runAction('send', state.forceSendUsers);
  }, [location.key, location.state, navigate, runAction]);

  const days = Object.entries(status?.days ?? {}).sort(([a, first], [b, second]) =>
    second - first || a.localeCompare(b, 'zh-CN'));
  const sentUsers = status?.sentUsers || [];
  const friends = status?.friendCount ?? 0;
  const checked = status?.daysUpdatedAt ? Date.parse(status.daysUpdatedAt) : NaN;
  const sentToday = status?.sentToday === true;
  const canAct = !!status && friends > 0;
  const sendLabel = busy === 'send' ? '发送中…' :
    failedUsers.length ? `重试 ${failedUsers.length} 位好友` : sentToday ? '选择好友重发' : '立即发送';

  return (
    <div className="mx-auto w-full max-w-[1360px] space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3.5">
          <span className="grid h-11 w-11 shrink-0 place-items-center rounded-2xl border border-pink-300/20 bg-pink-400/10 text-pink-300">
            <Sparkles size={23} aria-hidden="true" />
          </span>
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-white">AutoDouyinSpark</h1>
            <p className="mt-0.5 text-sm text-slate-400">{dateLabel.format(new Date())}</p>
          </div>
        </div>
        {status && (
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-white/10 bg-slate-950/25 px-3 py-2 text-sm">
            <span className={`h-2 w-2 rounded-full ${status.cookieValid ? 'bg-emerald-400' : 'bg-slate-500'}`} />
            <span className="text-slate-200">{status.cookieValid ? '已登录' : '登录状态待确认'}</span>
            {status.cookieNames?.length ? (
              <button type="button" onClick={() => cookieDialog.current?.showModal()}
                className="rounded-md p-1 text-slate-400 hover:bg-white/10 hover:text-white"
                aria-label="查看 Cookie 详情"><Info size={16} /></button>
            ) : (
              <button type="button" className="text-pink-300 hover:text-pink-100"
                onClick={() => navigate('/login')}>账户</button>
            )}
          </div>
        )}
      </header>

      {loading ? <LoadingSpinner message="读取首页状态…" /> : <UpdateBanner />}
      {feedback && (
        <div role={feedback.tone === 'error' ? 'alert' : 'status'} className={`flex items-start gap-2 rounded-xl border px-4 py-3 text-sm ${
          feedback.tone === 'success' ? 'border-emerald-400/20 bg-emerald-500/10 text-emerald-200'
            : feedback.tone === 'warning' ? 'border-amber-400/20 bg-amber-500/10 text-amber-100'
            : 'border-rose-400/20 bg-rose-500/10 text-rose-200'
        }`}>
          {feedback.tone === 'success' ? <CheckCircle size={17} className="mt-0.5 shrink-0" /> : <AlertCircle size={17} className="mt-0.5 shrink-0" />}
          {feedback.text}
        </div>
      )}
      {!loading && (
        <div className="grid gap-4 lg:grid-cols-[minmax(0,0.94fr)_minmax(0,1.06fr)]">
          <section aria-labelledby="today-heading" className="surface-card flex h-[382px] min-w-0 flex-col rounded-2xl p-5 sm:p-6">
            <div className="flex items-center justify-between gap-3">
              <h2 id="today-heading" className="text-lg font-semibold text-white">今日状态</h2>
              <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${
                sentToday ? 'bg-emerald-400/10 text-emerald-300' : 'bg-amber-400/10 text-amber-200'
              }`}>
                <span className="h-1.5 w-1.5 rounded-full bg-current" />
                {sentToday ? '已发送' : sentUsers.length ? '部分发送' : '待发送'}
              </span>
            </div>
            <dl className="mt-5 grid grid-cols-2 gap-3">
              <div className="min-w-0 rounded-xl border border-pink-300/10 bg-pink-400/[0.06] p-3 sm:p-4">
                <dt className="flex items-center gap-1.5 text-sm text-slate-300"><Flame size={16} className="shrink-0 text-pink-300" />连续续火</dt>
                <dd className="mt-2 text-3xl font-bold tabular-nums text-white">{status?.streak ?? '–'} <span className="text-sm font-normal text-slate-400">天</span></dd>
              </div>
              <div className="min-w-0 rounded-xl border border-sky-300/10 bg-sky-400/[0.06] p-3 sm:p-4">
                <dt className="flex items-center gap-1.5 text-sm text-slate-300"><Users size={16} className="shrink-0 text-sky-300" />追踪好友</dt>
                <dd className="mt-2 text-3xl font-bold tabular-nums text-white">{status?.friendCount ?? '–'} <span className="text-sm font-normal text-slate-400">人</span></dd>
              </div>
            </dl>
            <div className="mt-4 min-h-0 flex-1 overflow-auto rounded-xl border border-white/[0.07] bg-black/10 p-3.5">
              <p className="flex items-center gap-2 text-sm font-medium text-slate-200">
                <CheckCircle size={15} className={sentUsers.length ? 'text-emerald-300' : 'text-slate-500'} />
                {sentUsers.length ? `今日已发送给 ${sentUsers.length} 位好友` : '今日暂无发送记录'}
              </p>
              {sentUsers.length > 0 && <p className="mt-1.5 break-words text-sm text-slate-300">{sentUsers.join('、')}</p>}
              {status?.lastSend && <p className="mt-2 flex items-center gap-2 text-xs text-slate-400"><Clock size={13} /> 上次发送 {status.lastSend}</p>}
            </div>
            <div className="mt-4">
              <button type="button" className={`${buttonStyle} ${sentToday && !failedUsers.length ? 'border border-white/15 text-slate-100 hover:bg-white/10' : 'bg-pink-700 text-white hover:bg-pink-600'}`}
                disabled={!!busy || !canAct} onClick={() => {
                  if (failedUsers.length) void runAction('send', failedUsers);
                  else if (sentToday) navigate('/friends?mode=force-send');
                  else void runAction('send');
                }}>
                {busy === 'send' ? <RefreshCw size={16} className="animate-spin" /> : <Send size={16} />}
                {sendLabel}
              </button>
            </div>
          </section>

          <section aria-labelledby="days-heading" aria-busy={busy === 'refresh'} className="surface-card flex h-[382px] min-w-0 flex-col rounded-2xl p-5 sm:p-6">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 id="days-heading" className="text-lg font-semibold text-white">火花天数</h2>
                <p className="mt-1 text-xs text-slate-400">
                  {Number.isFinite(checked) ? `上次读取 ${refreshTime.format(checked)} · ${days.length} 位好友` : '暂无读取记录'}
                </p>
              </div>
              <button type="button" className={`${buttonStyle} border border-white/15 text-slate-100 hover:bg-white/10`}
                onClick={() => void runAction('refresh')} disabled={!!busy || !canAct}>
                <RefreshCw size={16} className={busy === 'refresh' ? 'animate-spin' : ''} />
                {busy === 'refresh' ? '读取中…' : '刷新天数'}
              </button>
            </div>
            {days.length > 0 ? (
              <ul aria-label="好友火花天数" tabIndex={0}
                className="mt-4 min-h-0 flex-1 space-y-2 overflow-y-auto rounded-xl pr-1 focus-visible:outline focus-visible:outline-2 focus-visible:outline-sky-300">
                {days.map(([name, count]) => (
                  <li key={name} className="flex min-w-0 items-center gap-3 rounded-xl border border-white/[0.06] bg-black/15 px-3 py-2">
                    <span className="relative grid h-9 w-9 shrink-0 place-items-center overflow-hidden rounded-full bg-pink-900/50 text-xs font-semibold text-pink-100">
                      {Array.from(name)[0]}
                      {status?.avatars?.[name] && <img src={status.avatars[name]} alt="" className="absolute inset-0 h-full w-full object-cover"
                        onError={event => { event.currentTarget.hidden = true; }} />}
                    </span>
                    <span className="min-w-0 flex-1 truncate text-sm font-medium text-slate-100" title={name}>{name}</span>
                    <span className="flex shrink-0 items-center gap-1.5 text-sm font-semibold tabular-nums text-orange-200">
                      <Flame size={15} aria-hidden="true" />{count}<span className="text-xs font-normal text-slate-400">天</span>
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="mt-4 grid min-h-0 flex-1 place-content-center justify-items-center gap-2 rounded-xl border border-dashed border-white/15 px-4 text-center">
                <Flame size={24} className="text-orange-300/80" />
                <p className="text-sm font-medium text-slate-200">{friends ? '暂无火花天数' : '暂无追踪好友'}</p>
                {friends ? <p className="text-xs text-slate-400">点击刷新天数读取私信会话。</p> :
                  <button type="button" onClick={() => navigate('/friends')} className="text-sm text-pink-300 hover:text-pink-100">前往好友管理</button>}
              </div>
            )}
          </section>
        </div>
      )}

      <dialog ref={cookieDialog} className="surface-card m-auto max-h-[75vh] w-80 max-w-[90vw] rounded-2xl p-5 text-slate-100 backdrop:bg-black/55">
        <div className="flex items-center justify-between gap-3">
          <h2 className="font-semibold">Cookie 详情</h2>
          <button type="button" aria-label="关闭" onClick={() => cookieDialog.current?.close()}
            className="rounded-md p-1.5 text-slate-400 hover:bg-white/10 hover:text-white"><X size={16} /></button>
        </div>
        <p className="mt-2 text-sm text-slate-400">共 {status?.cookieTotal ?? 0} 条，{status?.cookieValidCount ?? 0} 条有效</p>
        <ul className="mt-3 max-h-48 space-y-1 overflow-y-auto text-sm text-slate-300">
          {status?.cookieNames?.map((name, index) => <li key={`${name}-${index}`} className="break-all rounded bg-white/5 px-2 py-1">{name}</li>)}
        </ul>
      </dialog>
    </div>
  );
}
