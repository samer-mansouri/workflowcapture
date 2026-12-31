import type { ButtonHTMLAttributes } from 'react'
import { Icon, type IconName } from './Icon'
import { Link } from './Link'

type Look = { variant?: 'primary' | 'secondary' | 'quiet' | 'danger'; size?: 'regular' | 'small'; icon?: IconName }

function classes({ variant = 'secondary', size = 'regular' }: Look, extra?: string) {
  return ['button', `button-${variant}`, size === 'small' && 'button-small', extra].filter(Boolean).join(' ')
}

export function Button({
  variant,
  size,
  icon,
  busy = false,
  className,
  children,
  disabled,
  type = 'button',
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & Look & { busy?: boolean }) {
  return (
    <button
      {...rest}
      type={type}
      className={classes({ variant, size }, className)}
      disabled={disabled || busy}
      aria-busy={busy || undefined}
    >
      {icon && <Icon name={icon} />}
      {children}
    </button>
  )
}

export function LinkButton({
  href,
  variant,
  size,
  icon,
  children,
}: Look & { href: string; children: React.ReactNode }) {
  return (
    <Link href={href} className={classes({ variant, size })}>
      {icon && <Icon name={icon} />}
      {children}
    </Link>
  )
}
