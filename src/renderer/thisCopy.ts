import type { CopyInfo } from '../shared/copyInfo';

/** #6294: what this copy of the tutor is ({} for the ordinary app, the tablet and tests). */
export const thisCopy = (): CopyInfo => (typeof window === 'undefined' ? undefined : window.tutorBridge?.copy) ?? {};
