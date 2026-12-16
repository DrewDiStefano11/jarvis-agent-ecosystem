import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import { ChevronDown } from 'lucide-react'
import { NavIcon } from './NavIcon'
import '../styles/select-menu.css'

export interface SelectOption {
  value: string
  label: string
  description?: string
  icon?: string
  disabled?: boolean
}

interface SelectMenuProps {
  id?: string
  ariaLabel: string
  value: string
  options: SelectOption[]
  onChange: (value: string) => void
  disabled?: boolean
  searchable?: boolean
  searchPlaceholder?: string
  align?: 'left' | 'right'
  className?: string
}

export function SelectMenu({
  id,
  ariaLabel,
  value,
  options,
  onChange,
  disabled = false,
  searchable = false,
  searchPlaceholder = 'Filter options…',
  align = 'left',
  className = '',
}: SelectMenuProps) {
  const [open, setOpen] = useState(false)
  const [flipUp, setFlipUp] = useState(false)
  const [query, setQuery] = useState('')
  const [activeIndex, setActiveIndex] = useState(0)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const listId = useId()

  const selected = options.find(opt => opt.value === value) ?? options[0]
  const needle = query.trim().toLowerCase()
  const filtered = needle
    ? options.filter(opt => [opt.label, opt.description ?? '', opt.value].join(' ').toLowerCase().includes(needle))
    : options

  const closeMenu = (restoreFocus = false) => {
    setOpen(false)
    setQuery('')
    if (restoreFocus) triggerRef.current?.focus()
  }

  const toggleOpen = () => {
    if (disabled) return
    if (!open && triggerRef.current) {
      const rect = triggerRef.current.getBoundingClientRect()
      setFlipUp(window.innerHeight - rect.bottom < 270 && rect.top > 270)
      const currentIdx = Math.max(0, options.findIndex(opt => opt.value === value))
      setActiveIndex(currentIdx)
    }
    setOpen(prev => !prev)
  }

  useEffect(() => {
    if (!open) return
    if (searchable) {
      requestAnimationFrame(() => searchRef.current?.focus())
    }
    const handleOutside = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        closeMenu(false)
      }
    }
    document.addEventListener('mousedown', handleOutside)
    return () => document.removeEventListener('mousedown', handleOutside)
  }, [open, searchable])

  const selectOption = (opt: SelectOption) => {
    if (opt.disabled) return
    onChange(opt.value)
    closeMenu(true)
  }

  const handleKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (disabled) return
    if (!open) {
      if (['Enter', ' ', 'ArrowDown', 'ArrowUp'].includes(event.key)) {
        event.preventDefault()
        toggleOpen()
      }
      return
    }
    if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      closeMenu(true)
      return
    }
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      setActiveIndex(i => (filtered.length ? (i + 1) % filtered.length : 0))
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex(i => (filtered.length ? (i - 1 + filtered.length) % filtered.length : 0))
    } else if (event.key === 'Enter' && filtered[activeIndex]) {
      event.preventDefault()
      selectOption(filtered[activeIndex]!)
    }
  }

  return (
    <div ref={rootRef} className={`select-menu${className ? ` ${className}` : ''}`} onKeyDown={handleKeyDown}>
      <button
        ref={triggerRef}
        id={id}
        type="button"
        className="select-menu-trigger"
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-controls={listId}
        disabled={disabled}
        onClick={toggleOpen}
      >
        <span className="select-menu-trigger-main">
          {selected?.icon && <NavIcon name={selected.icon} />}
          <span className="select-menu-trigger-label">{selected?.label ?? value}</span>
        </span>
        <ChevronDown className="select-menu-chevron" aria-hidden="true" />
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: flipUp ? 6 : -6, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: flipUp ? 4 : -4, scale: 0.97 }}
            transition={{ duration: 0.14, ease: [0.2, 0, 0, 1] }}
            className={`select-menu-popover${align === 'right' ? ' align-right' : ''}${flipUp ? ' flip-up' : ''}`}
          >
            {searchable && (
              <div className="select-menu-search">
                <input
                  ref={searchRef}
                  type="search"
                  aria-label={`Search ${ariaLabel}`}
                  placeholder={searchPlaceholder}
                  value={query}
                  onChange={event => {
                    setQuery(event.target.value)
                    setActiveIndex(0)
                  }}
                />
              </div>
            )}
            <ul id={listId} className="select-menu-list" role="listbox" aria-label={ariaLabel}>
              {!filtered.length && <li className="select-menu-empty">No matching options</li>}
              {filtered.map((opt, idx) => {
                const isSelected = opt.value === value
                return (
                  <li key={opt.value} role="none">
                    <button
                      type="button"
                      role="option"
                      aria-selected={isSelected}
                      disabled={opt.disabled}
                      className={`select-menu-option${idx === activeIndex ? ' is-active' : ''}`}
                      onMouseEnter={() => setActiveIndex(idx)}
                      onClick={() => selectOption(opt)}
                    >
                      <span className="select-menu-option-body">
                        {opt.icon && (
                          <span className="select-menu-option-icon"><NavIcon name={opt.icon} /></span>
                        )}
                        <span className="select-menu-option-text">
                          <strong>{opt.label}</strong>
                          {opt.description && <small>{opt.description}</small>}
                        </span>
                      </span>
                      {isSelected && (
                        <span className="select-menu-check"><NavIcon name="check" /></span>
                      )}
                    </button>
                  </li>
                )
              })}
            </ul>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
