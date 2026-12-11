import { useCallback, useState } from 'react';

import { useLanguage } from '../../../contexts/LanguageContext';
import { useDependencyEffect } from '../../../hooks/useMountEffect';
import { getSchedulerStatus } from '../../../services/api';
import type { SchedulerJobStatus, SchedulerStatusResponse } from '../../../services/api';
import type { CustomSettingsFieldRendererProps } from './types';

const REFRESH_BUTTON_CLASS = [
  'rounded-lg border border-(--border-muted) px-3 py-1.5 text-xs font-medium',
  'transition-colors hover:bg-(--hover-surface) disabled:opacity-50',
].join(' ');
const ERROR_BANNER_CLASS = [
  'rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2',
  'text-xs text-red-400',
].join(' ');
const ERROR_DETAIL_CLASS = [
  'mt-3 break-words rounded-md bg-red-500/10 px-2 py-1.5',
  'text-xs text-red-400',
].join(' ');

const JOBS = [
  { id: 'rss', title: 'RSS' },
  { id: 'historical', title: 'Historical search' },
  { id: 'retry', title: 'Failed download recovery' },
  { id: 'hardcover', title: 'Hardcover sync' },
] as const;

function formatDate(value: string | null, locale: string): string {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return new Intl.DateTimeFormat(locale, {
    dateStyle: 'short',
    timeStyle: 'short',
  }).format(date);
}

function formatDuration(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '—';
  if (value < 1) return '< 1 s';
  if (value < 60) return `${Math.round(value)} s`;
  const minutes = Math.floor(value / 60);
  const seconds = Math.round(value % 60);
  return seconds ? `${minutes} min ${seconds} s` : `${minutes} min`;
}

function statusLabel(job: SchedulerJobStatus, t: (value: string) => string): string {
  if (!job.enabled) return t('Disabled');
  switch (job.status) {
    case 'running':
      return t('Running');
    case 'success':
      return t('Successful');
    case 'error':
      return t('Error');
    case 'interrupted':
      return t('Interrupted');
    case 'busy':
      return t('Busy');
    case 'unconfigured':
      return t('Not configured');
    case 'disabled':
      return t('Disabled');
    default:
      return t('Waiting');
  }
}

function statusTone(job: SchedulerJobStatus): string {
  if (!job.enabled || job.status === 'disabled') {
    return 'bg-(--bg-soft) text-(--text-muted)';
  }
  if (job.status === 'running') return 'bg-sky-500/15 text-sky-400';
  if (job.status === 'success') return 'bg-emerald-500/15 text-emerald-400';
  if (job.status === 'error' || job.status === 'interrupted') {
    return 'bg-red-500/15 text-red-400';
  }
  return 'bg-amber-500/15 text-amber-400';
}

function statusBadgeClass(job: SchedulerJobStatus): string {
  return ['rounded-full px-2 py-1 text-[11px] font-medium', statusTone(job)].join(' ');
}

function resultSummary(result: Record<string, unknown> | null): string | null {
  if (!result) return null;
  const entries = Object.entries(result)
    .filter(([, value]) => ['string', 'number', 'boolean'].includes(typeof value))
    .slice(0, 4)
    .map(([key, value]) => `${key}: ${String(value)}`);
  return entries.length ? entries.join(' · ') : null;
}

export const SchedulerStatusPanel = (_props: CustomSettingsFieldRendererProps) => {
  const { t, language } = useLanguage();
  const [data, setData] = useState<SchedulerStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const response = await getSchedulerStatus();
      setData(response);
      setError(null);
      setLastUpdated(new Date().toISOString());
    } catch (err) {
      setError(err instanceof Error ? err.message : t('Unable to retrieve scheduler status'));
    } finally {
      setIsLoading(false);
    }
  }, [t]);

  useDependencyEffect(() => {
    const initialRefresh = window.setTimeout(() => void refresh(), 0);
    const interval = window.setInterval(() => void refresh(), 10000);
    return () => {
      window.clearTimeout(initialRefresh);
      window.clearInterval(interval);
    };
  }, [refresh]);

  const locale = language === 'fr' ? 'fr-FR' : 'en-US';

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold">{t('Automation workers')}</h3>
          <p className="text-xs opacity-60">
            {t('Refreshes automatically every 10 seconds.')}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void refresh()}
          disabled={isLoading}
          className={REFRESH_BUTTON_CLASS}
        >
          {isLoading ? t('Refreshing…') : t('Refresh')}
        </button>
      </div>

      {error && (
        <div
          className={ERROR_BANNER_CLASS}
        >
          {error}
        </div>
      )}

      {isLoading && !data ? (
        <div className="rounded-lg border border-(--border-muted) p-4 text-sm opacity-60">
          {t('Loading scheduler status…')}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 xl:grid-cols-2">
          {JOBS.map((job) => {
            const status = data?.jobs[job.id];
            if (!status) {
              return (
                <div
                  key={job.id}
                  className="rounded-xl border border-(--border-muted) p-4 text-sm opacity-60"
                >
                  {t(job.title)} · {t('No status available')}
                </div>
              );
            }

            const summary = resultSummary(status.last_result);
            return (
              <article
                key={job.id}
                className="min-w-0 rounded-xl border border-(--border-muted) p-4"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <h4 className="text-sm font-semibold">{t(job.title)}</h4>
                  <span className={statusBadgeClass(status)}>
                    {statusLabel(status, t)}
                  </span>
                </div>
                <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 text-xs">
                  <div>
                    <dt className="opacity-60">{t('Last run')}</dt>
                    <dd className="mt-0.5 font-medium">
                      {formatDate(status.last_finished_at, locale)}
                    </dd>
                  </div>
                  <div>
                    <dt className="opacity-60">{t('Next run')}</dt>
                    <dd className="mt-0.5 font-medium">
                      {status.enabled ? formatDate(status.next_run_at, locale) : '—'}
                    </dd>
                  </div>
                  <div>
                    <dt className="opacity-60">{t('Duration')}</dt>
                    <dd className="mt-0.5 font-medium">
                      {formatDuration(status.duration_seconds)}
                    </dd>
                  </div>
                  <div>
                    <dt className="opacity-60">{t('Interval')}</dt>
                    <dd className="mt-0.5 font-medium">
                      {Math.max(1, Math.round(status.interval_seconds / 60))} min
                    </dd>
                  </div>
                </dl>
                {summary && (
                  <p className="mt-3 break-words text-xs opacity-70">{summary}</p>
                )}
                {status.last_error && (
                  <p className={ERROR_DETAIL_CLASS}>
                    {status.last_error}
                  </p>
                )}
              </article>
            );
          })}
        </div>
      )}

      {lastUpdated && (
        <p className="text-right text-[11px] opacity-50">
          {t('Updated at')} {formatDate(lastUpdated, locale)}
        </p>
      )}
    </section>
  );
};
