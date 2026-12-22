import { WorkSchedulerExtensionAbility, workScheduler } from '@kit.BackgroundTasksKit'
import { Transport } from '../core/Transport'
import { checkReminders } from '../device/Reminders'

export default class ReminderAbility extends WorkSchedulerExtensionAbility {
  private job?: Transport
  onWorkStart(work: workScheduler.WorkInfo): void {
    if (this.job) return
    const net = new Transport()
    this.job = net
    checkReminders(net, () => this.job === net).catch(() => {}).finally(() => {
      if (this.job === net) {
        this.job = undefined
        net.close()
      }
    })
  }
  onWorkStop(work: workScheduler.WorkInfo): void {
    this.job?.close()
    this.job = undefined
  }
}
