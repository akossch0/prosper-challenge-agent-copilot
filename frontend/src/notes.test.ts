import { expect, it } from 'vitest'
import { isLong, partsOf, titleOf, titleOfFile } from './notes'

it('keeps a pasted sentence in the message and makes a long text a note', () => {
  expect(isLong('Callers who move an appointment end up with two.')).toBe(false)
  expect(isLong('a\nb\nc\nd\ne\nf\ng')).toBe(true)
  expect(isLong('word '.repeat(100))).toBe(true)
})

it('names a note after its subject or its file', () => {
  expect(titleOf('From: Marlene\nSubject: Re: Re: phone assistant\n\nHi')).toBe('phone assistant')
  // A transcript by its meeting, a chat by its channel.
  expect(titleOf('Meeting: Lakeside kickoff, transcript\nTuesday, 10:02\n\nRuth: So')).toBe('Lakeside kickoff, transcript')
  expect(titleOf('Channel: Front desk chat, excerpt\n\nOmar 8:51  for the phone thing')).toBe('Front desk chat, excerpt')
  expect(titleOf('Ruth: The meeting: it was fine')).toBe('Pasted text')
  expect(titleOf('[00:11:52] Dana: ok so the phones')).toBe('Pasted text')
  expect(titleOfFile('2-front-desk-chat.txt')).toBe('Front desk chat')
})

it('splits a conversation into who said what, and leaves out the line that is the title', () => {
  const chat = 'Channel: Front desk\n\nOmar 8:51  for the phone thing\nOmar 8:52  full name\nRuth 8:58  yes'
  expect(partsOf(chat, 'Front desk')).toEqual([
    { who: 'Omar', time: '8:51', text: 'for the phone thing' },
    { who: '', time: '8:52', text: 'full name' },
    { who: 'Ruth', time: '8:58', text: 'yes' },
  ])
  expect(partsOf('[00:11:52] Dana: ok\nPriit: So?\nand then?\nDana: yes', 'Pasted text')).toEqual([
    { who: 'Dana', time: '00:11:52', text: 'ok' },
    { who: 'Priit', time: '', text: 'So?\nand then?' },
    { who: 'Dana', time: '', text: 'yes' },
  ])
})

it('keeps an email as paragraphs, under who it is from', () => {
  expect(partsOf('From: Ruth Hanley\nSubject: Re: Moving\n\nHi,\ngood call.\n\nOne: this\n- two', 'Moving')).toEqual([
    { head: true, text: 'From: Ruth Hanley' },
    { text: 'Hi,\ngood call.' },
    { text: 'One: this\n- two' },
  ])
  // Its own title, given by hand: nothing is left out.
  expect(partsOf('Subject: Moving\n\nHi', 'From Ruth')).toHaveLength(2)
})
