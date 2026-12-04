export type ScheduleMode =
  | 'hourly'
  | 'daily'
  | 'weekly'
  | 'every_n_days'
  | 'monthly'
  | 'custom';

export interface CronBuilderState {
  mode: ScheduleMode;
  everyHours: number; // 1, 2, 3, 4, 6, 8, 12
  everyDays: number; // 2..14
  hours: number[]; // sorted unique 0..23
  minute: number; // 0..59
  weekdays: number[]; // sorted unique 0 (Sun) .. 6 (Sat)
  monthDays: number[]; // sorted unique 1..28
  customExpr: string;
}

export const WEEKDAY_LABELS: { value: number; short: string; full: string }[] = [
  { value: 0, short: 'Sun', full: 'Sunday' },
  { value: 1, short: 'Mon', full: 'Monday' },
  { value: 2, short: 'Tue', full: 'Tuesday' },
  { value: 3, short: 'Wed', full: 'Wednesday' },
  { value: 4, short: 'Thu', full: 'Thursday' },
  { value: 5, short: 'Fri', full: 'Friday' },
  { value: 6, short: 'Sat', full: 'Saturday' },
];

export const HOUR_INTERVALS = [1, 2, 3, 4, 6, 8, 12];
export const DAY_INTERVALS = [2, 3, 4, 5, 7, 10, 14];

export function formatHourMinute(hour24: number, minute: number): string {
  const period = hour24 >= 12 ? 'PM' : 'AM';
  const h12 = hour24 % 12 === 0 ? 12 : hour24 % 12;
  return `${h12}:${String(minute).padStart(2, '0')} ${period}`;
}

function parseIntList(field: string, min: number, max: number): number[] | null {
  if (!/^\d+(,\d+)*$/.test(field)) return null;
  const nums = field.split(',').map((s) => Number(s));
  if (nums.some((n) => Number.isNaN(n) || n < min || n > max)) return null;
  return Array.from(new Set(nums)).sort((a, b) => a - b);
}

export function defaultBuilderState(): CronBuilderState {
  return {
    mode: 'daily',
    everyHours: 6,
    everyDays: 2,
    hours: [3],
    minute: 0,
    weekdays: [1, 3, 5],
    monthDays: [1],
    customExpr: '0 3 * * *',
  };
}

export function parseCronToBuilder(expr: string): CronBuilderState {
  const clean = (expr || '').trim();
  const base = { ...defaultBuilderState(), customExpr: clean || '0 3 * * *' };
  const parts = clean.split(/\s+/);
  if (parts.length !== 5) {
    return { ...base, mode: 'custom' };
  }

  const [minF, hourF, domF, monF, dowF] = parts;
  const minute = /^\d+$/.test(minF) ? Number(minF) : -1;
  if (minute < 0 || minute > 59 || monF !== '*') {
    return { ...base, mode: 'custom' };
  }

  // Every N hours: "<min> */N * * *" or "<min> * * * *"
  if (domF === '*' && dowF === '*' && (hourF === '*' || /^\*\/\d+$/.test(hourF))) {
    const step = hourF === '*' ? 1 : Number(hourF.slice(2));
    if (HOUR_INTERVALS.includes(step)) {
      return { ...base, mode: 'hourly', everyHours: step, minute };
    }
  }

  const parsedHours = parseIntList(hourF, 0, 23);
  if (!parsedHours || parsedHours.length === 0) {
    return { ...base, mode: 'custom' };
  }

  // Daily: "<min> <hours> * * *"
  if (domF === '*' && dowF === '*') {
    return { ...base, mode: 'daily', hours: parsedHours, minute };
  }

  // Weekly: "<min> <hours> * * <dow>"
  if (domF === '*' && dowF !== '*') {
    // Normalize 7 -> 0 (Sunday)
    const normalizedDow = dowF.replace(/\b7\b/g, '0');
    const days = parseIntList(normalizedDow, 0, 6);
    if (days && days.length > 0) {
      return { ...base, mode: 'weekly', hours: parsedHours, minute, weekdays: days };
    }
  }

  // Every N days: "<min> <hours> */N * *"
  if (/^\*\/\d+$/.test(domF) && dowF === '*') {
    const step = Number(domF.slice(2));
    if (step >= 2 && step <= 31) {
      return { ...base, mode: 'every_n_days', everyDays: step, hours: parsedHours, minute };
    }
  }

  // Monthly: "<min> <hours> <dom> * *"
  if (domF !== '*' && dowF === '*') {
    const mDays = parseIntList(domF, 1, 28);
    if (mDays && mDays.length > 0) {
      return { ...base, mode: 'monthly', hours: parsedHours, minute, monthDays: mDays };
    }
  }

  return { ...base, mode: 'custom' };
}

export function buildCronFromState(state: CronBuilderState): string {
  const m = Math.max(0, Math.min(59, Math.floor(state.minute || 0)));
  const hours =
    state.hours.length > 0
      ? Array.from(new Set(state.hours.map((h) => Math.max(0, Math.min(23, h))))).sort(
          (a, b) => a - b
        )
      : [3];
  const hourStr = hours.join(',');

  switch (state.mode) {
    case 'hourly': {
      const hStep = Math.max(1, Math.min(12, state.everyHours || 6));
      return hStep === 1 ? `${m} * * * *` : `${m} */${hStep} * * *`;
    }
    case 'daily':
      return `${m} ${hourStr} * * *`;
    case 'weekly': {
      const days =
        state.weekdays.length > 0
          ? Array.from(new Set(state.weekdays)).sort((a, b) => a - b)
          : [1];
      return `${m} ${hourStr} * * ${days.join(',')}`;
    }
    case 'every_n_days': {
      const dStep = Math.max(2, Math.min(31, state.everyDays || 2));
      return `${m} ${hourStr} */${dStep} * *`;
    }
    case 'monthly': {
      const mDays =
        state.monthDays.length > 0
          ? Array.from(new Set(state.monthDays)).sort((a, b) => a - b)
          : [1];
      return `${m} ${hourStr} ${mDays.join(',')} * *`;
    }
    case 'custom':
    default:
      return state.customExpr.trim();
  }
}

export function describeSchedule(state: CronBuilderState): string {
  const times = state.hours.map((h) => formatHourMinute(h, state.minute));
  const timeText =
    times.length <= 1
      ? times[0] || formatHourMinute(3, state.minute)
      : `${times.slice(0, -1).join(', ')} and ${times[times.length - 1]}`;

  switch (state.mode) {
    case 'hourly':
      if (state.everyHours === 1) {
        return `Runs every hour at :${String(state.minute).padStart(2, '0')} past the hour`;
      }
      return `Runs every ${state.everyHours} hours at :${String(state.minute).padStart(2, '0')} past the hour`;
    case 'daily':
      return `Runs every day at ${timeText}`;
    case 'weekly': {
      if (state.weekdays.length === 7) return `Runs every day at ${timeText}`;
      const names = state.weekdays
        .map((d) => WEEKDAY_LABELS.find((w) => w.value === d)?.short || String(d))
        .join(', ');
      return `Runs every ${names || 'Monday'} at ${timeText}`;
    }
    case 'every_n_days':
      return `Runs every ${state.everyDays} days at ${timeText}`;
    case 'monthly': {
      const days = state.monthDays.map((d) => `#${d}`).join(', ');
      return `Runs monthly on day ${days || '#1'} at ${timeText}`;
    }
    case 'custom':
    default:
      return `Custom cron expression: ${state.customExpr || '(empty)'}`;
  }
}
