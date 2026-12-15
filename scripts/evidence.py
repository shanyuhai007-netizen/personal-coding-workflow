#!/usr/bin/env python3
"""Local evidence helpers. Records are declarations, not runtime attestations."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


def is_v2(task):
    """Only records that explicitly selected the v2 contract take the v2 rules."""
    return task.get('schema') == 2 or task.get('version') == 2


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def git(repo, *args, env=None):
    return subprocess.check_output(['git', '-C', str(repo), *args], env=env).decode().strip()


def head(repo):
    return git(repo, 'rev-parse', 'HEAD')


def commit_tree(repo, ref='HEAD'):
    return git(repo, 'rev-parse', ref + '^{tree}')


def is_ancestor(repo, ancestor, descendant='HEAD'):
    return subprocess.run(['git', '-C', str(repo), 'merge-base', '--is-ancestor', ancestor, descendant],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


SHELLS = {'sh', 'bash', 'dash', 'zsh', 'ksh'}
SHELL_DEPTH_LIMIT = 12
SHELL_LONG_FLAGS = {
    '--debug', '--debugger', '--dump-po-strings', '--dump-strings', '--help', '--login',
    '--noediting', '--noprofile', '--norc', '--posix', '--pretty-print', '--restricted',
    '--verbose', '--version', '--no-globalrcs', '--no-rcs',
}
SHELL_LONG_WITH_ARG = {'--rcfile', '--init-file', '--init_file', '--emulate'}


class _ShellSyntaxError(ValueError):
    """Shell text cannot be statically parsed by the pipefail guard; refuses closed."""


class _ShellToken:
    __slots__ = ('kind', 'value', 'subs', 'dynamic', 'quoted', 'glob', 'pattern', 'pos', 'op',
                 'body', 'body_quoted', 'body_subs', 'strip_tabs')

    def __init__(self, kind, value='', pos=0, op='', subs=None, dynamic=False, quoted=False,
                 glob=False, pattern=None):
        self.kind = kind
        self.value = value
        self.op = op
        self.pos = pos
        self.subs = subs if subs is not None else []
        self.dynamic = dynamic
        self.quoted = quoted
        self.glob = glob
        self.pattern = pattern
        self.body = None
        self.body_quoted = False
        self.body_subs = None
        self.strip_tabs = False


def _ansic_decode(text):
    """Decode the body of a $'...' ANSI-C quote for heredoc delimiters and word values."""
    out = []
    index = 0
    simple = {'a': '\a', 'b': '\b', 'e': '\x1b', 'E': '\x1b', 'f': '\f', 'n': '\n',
              'r': '\r', 't': '\t', 'v': '\v', '\\': '\\', "'": "'", '"': '"', '?': '?'}
    while index < len(text):
        char = text[index]
        if char != '\\' or index + 1 >= len(text):
            out.append(char)
            index += 1
            continue
        nxt = text[index + 1]
        if nxt in simple:
            out.append(simple[nxt])
            index += 2
            continue
        if nxt in '01234567':
            end = index + 1
            digits = ''
            while end < len(text) and len(digits) < 3 and text[end] in '01234567':
                digits += text[end]
                end += 1
            out.append(chr(int(digits, 8) & 0xFF))
            index = end
            continue
        if nxt == 'x':
            end = index + 2
            digits = ''
            while end < len(text) and len(digits) < 2 and text[end] in '0123456789abcdefABCDEF':
                digits += text[end]
                end += 1
            if digits:
                out.append(chr(int(digits, 16)))
                index = end
                continue
            out.append('\\x')
            index += 2
            continue
        if nxt in ('u', 'U'):
            limit = 4 if nxt == 'u' else 8
            end = index + 2
            digits = ''
            while end < len(text) and len(digits) < limit and text[end] in '0123456789abcdefABCDEF':
                digits += text[end]
                end += 1
            if digits:
                code = int(digits, 16)
                out.append(chr(code) if code <= 0x10FFFF else '\ufffd')
                index = end
                continue
            out.append('\\' + nxt)
            index += 2
            continue
        if nxt == 'c' and index + 2 < len(text):
            out.append(chr(ord(text[index + 2].upper()) & 0x1F))
            index += 3
            continue
        out.append('\\' + nxt)
        index += 2
    return ''.join(out)


def _extract_delimited(text, start, opener='(', closer=')', arithmetic=False):
    """Shared quote/escape-aware scanner for arithmetic expansions and similar balanced groups."""
    depth = 0 if arithmetic else 1
    index = start
    out = []
    single = double = False
    while index < len(text):
        char = text[index]
        if single:
            out.append(char)
            if char == "'":
                single = False
            index += 1
            continue
        if double:
            out.append(char)
            if char == '\\' and index + 1 < len(text):
                out.append(text[index + 1])
                index += 2
                continue
            if char == '"':
                double = False
            index += 1
            continue
        if char == "'":
            single = True
            out.append(char)
            index += 1
            continue
        if char == '"':
            double = True
            out.append(char)
            index += 1
            continue
        if char == '\\' and index + 1 < len(text):
            out.append(char)
            out.append(text[index + 1])
            index += 2
            continue
        if arithmetic:
            if char == '(':
                depth += 1
                out.append(char)
                index += 1
                continue
            if char == ')':
                if depth == 0 and index + 1 < len(text) and text[index + 1] == ')':
                    return ''.join(out), index + 2
                if depth > 0:
                    depth -= 1
                out.append(char)
                index += 1
                continue
        else:
            if char == opener:
                depth += 1
                out.append(char)
                index += 1
                continue
            if char == closer:
                depth -= 1
                if depth == 0:
                    return ''.join(out), index + 1
                out.append(char)
                index += 1
                continue
        out.append(char)
        index += 1
    raise _ShellSyntaxError('unterminated arithmetic or grouped expansion in shell body')


def _extract_arithmetic(text, start):
    return _extract_delimited(text, start, arithmetic=True)


def _extract_backticks(text, start):
    index = start
    out = []
    while index < len(text):
        char = text[index]
        if char == '\\' and index + 1 < len(text):
            out.append(char)
            out.append(text[index + 1])
            index += 2
            continue
        if char == '`':
            return ''.join(out), index + 1
        out.append(char)
        index += 1
    raise _ShellSyntaxError('unterminated backtick substitution in shell body')


def _extract_parameter_expansion(text, start, base, depth):
    """Return (inner body, index after closing }) handling nested braces and substitutions."""
    index = start
    depth_braces = 1
    out = []
    while index < len(text):
        char = text[index]
        if char == '\\' and index + 1 < len(text):
            out.append(char)
            out.append(text[index + 1])
            index += 2
            continue
        if char == '`':
            inner, end = _extract_backticks(text, index + 1)
            out.append(text[index:end])
            index = end
            continue
        if char == '$' and index + 1 < len(text):
            nxt = text[index + 1]
            if nxt == '(':
                if index + 2 < len(text) and text[index + 2] == '(':
                    inner, end = _extract_arithmetic(text, index + 3)
                    out.append(text[index:end])
                    index = end
                    continue
                _, end = _find_substitution_end(text, index + 2, base, depth)
                out.append(text[index:end])
                index = end
                continue
            if nxt == '{':
                depth_braces += 1
                out.append('${')
                index += 2
                continue
        if char == '{':
            depth_braces += 1
            out.append(char)
            index += 1
            continue
        if char == '}':
            depth_braces -= 1
            if depth_braces == 0:
                return ''.join(out), index + 1
            out.append(char)
            index += 1
            continue
        out.append(char)
        index += 1
    raise _ShellSyntaxError('unterminated parameter expansion in shell body')


def _embedded_substitutions(text, base, depth):
    """Command substitutions hidden inside arithmetic, parameter expansion or heredoc bodies."""
    if depth >= SHELL_DEPTH_LIMIT:
        raise _ShellSyntaxError('shell nesting exceeds the pipefail guard limit')
    subs = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == '\\' and index + 1 < length:
            index += 2
            continue
        if char == '`':
            inner, end = _extract_backticks(text, index + 1)
            subs.append(inner)
            index = end
            continue
        if char == '$' and index + 1 < length:
            nxt = text[index + 1]
            if nxt == '(':
                if index + 2 < length and text[index + 2] == '(':
                    inner, end = _extract_arithmetic(text, index + 3)
                    subs.extend(_embedded_substitutions(inner, base, depth + 1))
                    index = end
                    continue
                inner, end = _find_substitution_end(text, index + 2, base, depth)
                subs.append(inner)
                index = end
                continue
            if nxt == '{':
                inner, end = _extract_parameter_expansion(text, index + 2, base, depth)
                subs.extend(_embedded_substitutions(inner, base, depth + 1))
                index = end
                continue
        index += 1
    return subs


def _find_substitution_end(text, start, base, depth):
    """Find the matching ')' of a command substitution using the shell parser grammar."""
    if depth >= SHELL_DEPTH_LIMIT:
        raise _ShellSyntaxError('shell nesting exceeds the pipefail guard limit')
    lexer = _ShellLexer(text[start:], base, depth + 1)
    parser = _ShellParser(lexer, base, depth + 1, guard=False)
    parser.parse_list(False, False, stop_ops={')'})
    token = parser.peek()
    if token is None or token.kind != 'op' or token.op != ')':
        raise _ShellSyntaxError('unterminated command substitution in shell body')
    body = text[start:start + token.pos]
    return body, start + token.pos + 1


class _ShellLexer:
    """Quote-aware shell lexer with shell quote removal, heredocs and recursive substitutions."""

    def __init__(self, text, base, depth=0):
        self.text = text
        self.base = Path(base)
        self.depth = depth
        self.length = len(text)
        self.pos = 0
        self.pending_heredocs = []

    def next_token(self):
        while True:
            while self.pos < self.length:
                char = self.text[self.pos]
                if char in ' \t\r':
                    self.pos += 1
                    continue
                if char == '\\' and self.pos + 1 < self.length and self.text[self.pos + 1] == '\n':
                    self.pos += 2
                    continue
                break
            if self.pos >= self.length:
                if self.pending_heredocs:
                    self._consume_heredocs(at_eof=True)
                return None
            char = self.text[self.pos]
            start = self.pos
            if char == '#':
                while self.pos < self.length and self.text[self.pos] != '\n':
                    self.pos += 1
                continue
            if char == '\n':
                self.pos += 1
                token = _ShellToken('op', op='\n', pos=start)
                if self.pending_heredocs:
                    self._consume_heredocs()
                return token
            if char == ';':
                for candidate in (';;&', ';;', ';&'):
                    if self.text.startswith(candidate, self.pos):
                        self.pos += len(candidate)
                        return _ShellToken('op', op=candidate, pos=start)
                self.pos += 1
                return _ShellToken('op', op=';', pos=start)
            if char == '|':
                for candidate in ('||', '|&'):
                    if self.text.startswith(candidate, self.pos):
                        self.pos += len(candidate)
                        return _ShellToken('op', op=candidate, pos=start)
                self.pos += 1
                return _ShellToken('op', op='|', pos=start)
            if char == '&':
                if self.text.startswith('&>>', self.pos):
                    self.pos += 3
                    token = _ShellToken('redir', op='&>>', pos=start)
                    return token
                if self.text.startswith('&>', self.pos):
                    self.pos += 2
                    return _ShellToken('redir', op='&>', pos=start)
                if self.text.startswith('&&', self.pos):
                    self.pos += 2
                    return _ShellToken('op', op='&&', pos=start)
                self.pos += 1
                return _ShellToken('op', op='&', pos=start)
            if char == '(':
                if self.text.startswith('((', self.pos):
                    inner, end = _extract_arithmetic(self.text, self.pos + 2)
                    raw = self.text[self.pos:end]
                    self.pos = end
                    subs = _embedded_substitutions(inner, self.base, self.depth + 1)
                    return _ShellToken('word', raw, pos=start, subs=subs, dynamic=True)
                self.pos += 1
                return _ShellToken('op', op='(', pos=start)
            if char == ')':
                self.pos += 1
                return _ShellToken('op', op=')', pos=start)
            if char in '<>' and self.pos + 1 < self.length and self.text[self.pos + 1] == '(':
                return self._read_word()
            if char in '<>':
                for candidate in ('<<<', '<<-', '<<', '<>', '>>', '>&', '<&', '>|', '>', '<'):
                    if self.text.startswith(candidate, self.pos):
                        self.pos += len(candidate)
                        token = _ShellToken('redir', op=candidate, pos=start)
                        if candidate in ('<<', '<<-'):
                            token.strip_tabs = candidate == '<<-'
                            while self.pos < self.length and self.text[self.pos] in ' \t':
                                self.pos += 1
                            if self.pos >= self.length or self.text[self.pos] in '\n;|&()<>':
                                raise _ShellSyntaxError('here-document redirection needs a delimiter')
                            delimiter = self._read_word()
                            if not delimiter.value and not delimiter.quoted:
                                raise _ShellSyntaxError('here-document redirection needs a delimiter')
                            self.pending_heredocs.append(
                                (token, delimiter.value, delimiter.quoted, token.strip_tabs))
                        return token
                raise _ShellSyntaxError('unsupported shell redirection')
            token = self._read_word()
            if (token.value.isdigit() and not token.quoted and not token.dynamic
                    and self.pos < self.length and self.text[self.pos] in '<>'
                    and not (self.pos + 1 < self.length and self.text[self.pos + 1] == '(')):
                continue
            return token

    def _consume_heredocs(self, at_eof=False):
        while self.pending_heredocs:
            token, delimiter, delimiter_quoted, strip_tabs = self.pending_heredocs.pop(0)
            lines = []
            while self.pos < self.length:
                line_end = self.text.find('\n', self.pos)
                if line_end == -1:
                    line = self.text[self.pos:]
                    self.pos = self.length
                else:
                    line = self.text[self.pos:line_end]
                    self.pos = line_end + 1
                compare = line.lstrip('\t') if strip_tabs else line
                if compare == delimiter:
                    break
                if strip_tabs:
                    line = line.lstrip('\t')
                lines.append(line)
                if line_end != -1:
                    lines.append('\n')
            body = ''.join(lines)
            token.body = body
            token.body_quoted = delimiter_quoted
            if delimiter_quoted:
                token.body_subs = []
            else:
                token.body_subs = _embedded_substitutions(body, self.base, self.depth + 1)

    def _read_word(self):
        start = self.pos
        text = self.text
        value = []
        pattern = []
        subs = []
        state = {'dynamic': False, 'quoted': False, 'glob': False}

        def add_literal(ch):
            value.append(ch)
            if pattern is not None:
                pattern.append(re.escape(ch))

        def mark_dynamic():
            state['dynamic'] = True
            nonlocal pattern
            pattern = None

        def add_expansion(raw, bodies):
            value.append(raw)
            mark_dynamic()
            subs.extend(bodies)

        def read_single_quote():
            self.pos += 1
            while self.pos < self.length:
                if text[self.pos] == "'":
                    self.pos += 1
                    return
                add_literal(text[self.pos])
                self.pos += 1
            raise _ShellSyntaxError('unterminated single quote in shell body')

        def read_ansic_quote():
            self.pos += 1
            raw = []
            while self.pos < self.length:
                char = text[self.pos]
                if char == '\\' and self.pos + 1 < self.length:
                    raw.append(char)
                    raw.append(text[self.pos + 1])
                    self.pos += 2
                    continue
                if char == "'":
                    self.pos += 1
                    for decoded in _ansic_decode(''.join(raw)):
                        add_literal(decoded)
                    return
                raw.append(char)
                self.pos += 1
            raise _ShellSyntaxError("unterminated $'...' quote in shell body")

        def read_double_quote():
            self.pos += 1
            while self.pos < self.length:
                char = text[self.pos]
                if char == '"':
                    self.pos += 1
                    return
                if char == '\\' and self.pos + 1 < self.length:
                    nxt = text[self.pos + 1]
                    if nxt == '\n':
                        self.pos += 2
                        continue
                    if nxt in '$`"\\':
                        add_literal(nxt)
                    else:
                        add_literal('\\')
                        add_literal(nxt)
                    self.pos += 2
                    continue
                if char == '`':
                    inner, end = _extract_backticks(text, self.pos + 1)
                    add_expansion(text[self.pos:end], [inner])
                    self.pos = end
                    continue
                if char == '$' and self.pos + 1 < self.length:
                    nxt = text[self.pos + 1]
                    if nxt == '(':
                        if self.pos + 2 < self.length and text[self.pos + 2] == '(':
                            inner, end = _extract_arithmetic(text, self.pos + 3)
                            raw = text[self.pos:end]
                            add_expansion(raw, _embedded_substitutions(inner, self.base, self.depth + 1))
                            self.pos = end
                            continue
                        body, end = _find_substitution_end(text, self.pos + 2, self.base, self.depth)
                        add_expansion(text[self.pos:end], [body])
                        self.pos = end
                        continue
                    if nxt == '{':
                        inner, end = _extract_parameter_expansion(text, self.pos + 2, self.base, self.depth)
                        add_expansion(text[self.pos:end], _embedded_substitutions(inner, self.base, self.depth + 1))
                        self.pos = end
                        continue
                    if nxt in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789?$!#@*-':
                        add_literal('$')
                        state['dynamic'] = True
                        nonlocal pattern
                        pattern = None
                        self.pos += 1
                        continue
                add_literal(char)
                self.pos += 1
            raise _ShellSyntaxError('unterminated double quote in shell body')

        while self.pos < self.length:
            char = text[self.pos]
            if char in ' \t\r\n':
                break
            if char in ';|&()<>':
                if char in '<>' and self.pos + 1 < self.length and text[self.pos + 1] == '(':
                    body, end = _find_substitution_end(text, self.pos + 2, self.base, self.depth)
                    add_expansion(text[self.pos:end], [body])
                    self.pos = end
                    continue
                break
            if char == "'":
                state['quoted'] = True
                read_single_quote()
                continue
            if char == '"':
                state['quoted'] = True
                read_double_quote()
                continue
            if char == '\\':
                state['quoted'] = True
                if self.pos + 1 < self.length:
                    if text[self.pos + 1] == '\n':
                        self.pos += 2
                        continue
                    add_literal(text[self.pos + 1])
                    self.pos += 2
                else:
                    add_literal('\\')
                    self.pos += 1
                continue
            if char == '`':
                inner, end = _extract_backticks(text, self.pos + 1)
                add_expansion(text[self.pos:end], [inner])
                self.pos = end
                continue
            if char == '$' and self.pos + 1 < self.length:
                nxt = text[self.pos + 1]
                if nxt == "'":
                    state['quoted'] = True
                    self.pos += 1
                    read_ansic_quote()
                    continue
                if nxt == '"':
                    state['quoted'] = True
                    self.pos += 1
                    read_double_quote()
                    continue
                if nxt == '(':
                    if self.pos + 2 < self.length and text[self.pos + 2] == '(':
                        inner, end = _extract_arithmetic(text, self.pos + 3)
                        add_expansion(text[self.pos:end], _embedded_substitutions(inner, self.base, self.depth + 1))
                        self.pos = end
                        continue
                    body, end = _find_substitution_end(text, self.pos + 2, self.base, self.depth)
                    add_expansion(text[self.pos:end], [body])
                    self.pos = end
                    continue
                if nxt == '{':
                    inner, end = _extract_parameter_expansion(text, self.pos + 2, self.base, self.depth)
                    add_expansion(text[self.pos:end], _embedded_substitutions(inner, self.base, self.depth + 1))
                    self.pos = end
                    continue
                add_literal('$')
                mark_dynamic()
                self.pos += 1
                continue
            if char == '*':
                state['glob'] = True
                value.append('*')
                if pattern is not None:
                    pattern.append('.*')
                self.pos += 1
                continue
            if char == '?':
                state['glob'] = True
                value.append('?')
                if pattern is not None:
                    pattern.append('.')
                self.pos += 1
                continue
            if char == '[':
                close = self._bracket_end(text, self.pos)
                if close is not None:
                    state['glob'] = True
                    raw = text[self.pos:close + 1]
                    value.append(raw)
                    if pattern is not None:
                        cls = raw[1:-1]
                        if cls.startswith('!'):
                            cls = '^' + cls[1:]
                        pattern.append('[' + cls + ']')
                    self.pos = close + 1
                    continue
                add_literal('[')
                self.pos += 1
                continue
            add_literal(char)
            self.pos += 1
        word_pattern = None
        if not state['dynamic'] and pattern is not None:
            word_pattern = ''.join(pattern)
        return _ShellToken('word', ''.join(value), pos=start, subs=subs,
                           dynamic=state['dynamic'], quoted=state['quoted'],
                           glob=state['glob'], pattern=word_pattern)

    @staticmethod
    def _bracket_end(text, start):
        index = start + 1
        if index < len(text) and text[index] in '!^':
            index += 1
        if index < len(text) and text[index] == ']':
            index += 1
        while index < len(text):
            if text[index] == ']':
                return index
            if text[index] in '\n\\':
                return None
            index += 1
        return None


def _env_split_entries(split_string):
    try:
        parts = shlex.split(split_string)
    except ValueError:
        raise ValueError('env -S split string could not be parsed for pipefail guard')
    return [(part, False) for part in parts]


def _unwrap_command(argv, allow_builtin=False):
    """Shared command-prefix unwrapper: env/command/exec (and shell builtin) options fail closed."""
    entries = [((item, False) if isinstance(item, str) else (str(item[0]), bool(item[1])))
               for item in argv]
    while entries:
        value, dynamic = entries[0]
        if dynamic:
            break
        name = Path(value).name
        if name == 'env':
            rest = list(entries[1:])
            index = 0
            while index < len(rest):
                item, item_dynamic = rest[index]
                if item_dynamic:
                    raise ValueError('Dynamic env argument cannot be verified for pipefail guard')
                if item == '--':
                    index += 1
                    while index < len(rest):
                        value, value_dynamic = rest[index]
                        if value_dynamic:
                            raise ValueError('Dynamic env argument cannot be verified for pipefail guard')
                        if '=' in value and not value.startswith('='):
                            index += 1
                            continue
                        break
                    break
                if item == '-':
                    index += 1
                    continue
                if item.startswith('--'):
                    option, separator, attached = item.partition('=')
                    if option in ('--ignore-environment', '--null', '--debug', '--list-signal-handling'):
                        index += 1
                        continue
                    if option in ('--block-signal', '--default-signal', '--ignore-signal'):
                        index += 1
                        continue
                    if option in ('--help', '--version'):
                        return []
                    if option in ('--unset', '--chdir', '--split-string', '--argv0'):
                        if separator:
                            argument = attached
                            index += 1
                        else:
                            if index + 1 >= len(rest):
                                raise ValueError('env option ' + option + ' needs an argument for pipefail guard')
                            argument, arg_dynamic = rest[index + 1]
                            if arg_dynamic:
                                raise ValueError('Dynamic env option argument cannot be verified for pipefail guard')
                            index += 2
                        if option == '--split-string':
                            rest = _env_split_entries(argument) + rest[index:]
                            index = 0
                        continue
                    raise ValueError('Unsupported env long option for pipefail guard: ' + item)
                if item.startswith('-') and len(item) > 1:
                    cluster = item[1:]
                    position = 0
                    split_argument = None
                    while position < len(cluster):
                        letter = cluster[position]
                        if letter in ('i', '0', 'v'):
                            position += 1
                            continue
                        if letter in ('u', 'C', 'S'):
                            remainder = cluster[position + 1:]
                            if remainder:
                                argument = remainder
                                position = len(cluster)
                            else:
                                if index + 1 >= len(rest):
                                    raise ValueError('env option -' + letter + ' needs an argument for pipefail guard')
                                argument, arg_dynamic = rest[index + 1]
                                if arg_dynamic:
                                    raise ValueError('Dynamic env option argument cannot be verified for pipefail guard')
                                index += 1
                                position = len(cluster)
                            if letter == 'S':
                                split_argument = argument
                            continue
                        raise ValueError('Unsupported env short option for pipefail guard: -' + letter)
                    index += 1
                    if split_argument is not None:
                        rest = _env_split_entries(split_argument) + rest[index:]
                        index = 0
                    continue
                if '=' in item and not item.startswith('='):
                    index += 1
                    continue
                break
            entries = rest[index:]
            continue
        if name == 'command':
            rest = list(entries[1:])
            index = 0
            while index < len(rest):
                item, item_dynamic = rest[index]
                if item_dynamic:
                    raise ValueError('Dynamic command option cannot be verified for pipefail guard')
                if item == '--':
                    index += 1
                    break
                if item in ('-v', '-V'):
                    return []
                if item == '-p':
                    index += 1
                    continue
                if item.startswith('-') and item != '-':
                    raise ValueError('Unsupported command option for pipefail guard: ' + item)
                break
            entries = rest[index:]
            continue
        if name == 'exec':
            rest = list(entries[1:])
            index = 0
            while index < len(rest):
                item, item_dynamic = rest[index]
                if item_dynamic:
                    raise ValueError('Dynamic exec option cannot be verified for pipefail guard')
                if item == '--':
                    index += 1
                    break
                if item == '-a':
                    if index + 1 >= len(rest):
                        raise ValueError('exec -a needs an argument for pipefail guard')
                    if rest[index + 1][1]:
                        raise ValueError('Dynamic exec option argument cannot be verified for pipefail guard')
                    index += 2
                    continue
                if item in ('-c', '-l'):
                    index += 1
                    continue
                if item.startswith('-') and item != '-':
                    raise ValueError('Unsupported exec option for pipefail guard: ' + item)
                break
            entries = rest[index:]
            continue
        if allow_builtin and name == 'builtin':
            rest = list(entries[1:])
            if rest and rest[0][0] == '--' and not rest[0][1]:
                rest = rest[1:]
            entries = rest
            continue
        break
    return entries


def _as_entries(args):
    return [((item, False) if isinstance(item, str) else (str(item[0]), bool(item[1])))
            for item in args]


def _shell_parse(args):
    """Parse shell invocation options; return (pipefail, -c body, script, stdin mode, help/version)."""
    entries = _as_entries(args)
    pipefail = False
    command = None
    script = None
    saw_command = False
    stdin_mode = False
    help_version = False
    index = 0
    while index < len(entries):
        item, dynamic = entries[index]
        if dynamic:
            raise ValueError('Dynamic shell argument cannot be verified for pipefail guard')
        if item == '--':
            index += 1
            if index < len(entries):
                value, value_dynamic = entries[index]
                if saw_command:
                    command = (value, value_dynamic)
                elif not stdin_mode:
                    script = (value, value_dynamic)
            break
        if item.startswith('-') and item != '-' and not item.startswith('--'):
            cluster = item[1:]
            position = 0
            while position < len(cluster):
                letter = cluster[position]
                if letter == 'c':
                    saw_command = True
                    position += 1
                    continue
                if letter == 's':
                    stdin_mode = True
                    position += 1
                    continue
                if letter == 'o':
                    remainder = cluster[position + 1:]
                    if remainder:
                        if remainder == 'pipefail':
                            pipefail = True
                        position = len(cluster)
                    else:
                        if index + 1 >= len(entries):
                            raise ValueError('Shell -o option needs an argument for pipefail guard')
                        index += 1
                        value, value_dynamic = entries[index]
                        if value_dynamic:
                            raise ValueError('Dynamic shell option argument cannot be verified for pipefail guard')
                        if value == 'pipefail':
                            pipefail = True
                        position += 1
                    continue
                if letter == 'O':
                    remainder = cluster[position + 1:]
                    if remainder:
                        position = len(cluster)
                    else:
                        if index + 1 >= len(entries):
                            raise ValueError('Shell -O option needs an argument for pipefail guard')
                        value, value_dynamic = entries[index + 1]
                        if value_dynamic:
                            raise ValueError('Dynamic shell option argument cannot be verified for pipefail guard')
                        index += 1
                        position += 1
                    continue
                position += 1
            index += 1
            continue
        if item.startswith('+') and len(item) > 1:
            cluster = item[1:]
            position = 0
            while position < len(cluster):
                letter = cluster[position]
                if letter == 'o':
                    remainder = cluster[position + 1:]
                    if remainder:
                        if remainder == 'pipefail':
                            pipefail = False
                        position = len(cluster)
                    else:
                        if index + 1 < len(entries):
                            index += 1
                            value, value_dynamic = entries[index]
                            if value_dynamic:
                                raise ValueError('Dynamic shell option argument cannot be verified for pipefail guard')
                            if value == 'pipefail':
                                pipefail = False
                        position += 1
                    continue
                if letter == 'O':
                    remainder = cluster[position + 1:]
                    if remainder:
                        position = len(cluster)
                    else:
                        if index + 1 < len(entries):
                            if entries[index + 1][1]:
                                raise ValueError('Dynamic shell option argument cannot be verified for pipefail guard')
                            index += 1
                        position += 1
                    continue
                position += 1
            index += 1
            continue
        if item.startswith('--'):
            name, separator, _ = item.partition('=')
            if name in SHELL_LONG_WITH_ARG:
                if separator:
                    index += 1
                    continue
                if index + 1 >= len(entries):
                    raise ValueError('Shell long option ' + name + ' needs an argument for pipefail guard')
                if entries[index + 1][1]:
                    raise ValueError('Dynamic shell option argument cannot be verified for pipefail guard')
                index += 2
                continue
            if name in SHELL_LONG_FLAGS:
                if name in ('--help', '--version'):
                    help_version = True
                index += 1
                continue
            raise ValueError('Unsupported shell long option for pipefail guard: ' + item)
        if item == '-' and not saw_command:
            stdin_mode = True
            break
        if saw_command:
            command = (item, dynamic)
        elif stdin_mode:
            break
        else:
            script = (item, dynamic)
        break
    return pipefail, command, script, stdin_mode, help_version


def _shebang_shell_args(path):
    try:
        with path.open('rb') as handle:
            first = handle.readline(512)
    except OSError:
        return None
    if not first.startswith(b'#!'):
        return None
    line = first[2:].decode('utf-8', 'replace').strip()
    try:
        parts = shlex.split(line)
    except ValueError:
        parts = line.split()
    if not parts:
        return None
    parts.append(str(path))
    entries = _unwrap_command(parts, allow_builtin=False)
    if not entries or Path(entries[0][0]).name not in SHELLS:
        return None
    return entries[1:]


def _special_input_path(value):
    """Runtime fd/stdin paths whose contents cannot be verified from the workspace."""
    text = str(value)
    return (text in ('-', '/dev/stdin', '/dev/fd/0', '/proc/self/fd/0')
            or text.startswith('/dev/fd/') or text.startswith('/proc/self/fd/')
            or text.startswith('/dev/std'))


def _shell_invocation(argv, base):
    entries = _unwrap_command(argv, allow_builtin=False)
    if not entries:
        return None
    value, dynamic = entries[0]
    if dynamic or _special_input_path(value):
        return None
    if Path(value).name in SHELLS:
        return entries[1:]
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = Path(base) / candidate
    if candidate.is_file():
        return _shebang_shell_args(candidate)
    return None


class _ShellStream:
    def __init__(self, lexer):
        self.lexer = lexer
        self.buffer = []

    def peek(self, offset=0):
        while len(self.buffer) <= offset:
            if self.buffer and self.buffer[-1] is None:
                return None
            self.buffer.append(self.lexer.next_token())
        return self.buffer[offset]

    def pop(self):
        token = self.peek(0)
        if token is not None:
            self.buffer.pop(0)
        return token


class _ShellParser:
    """Fail-closed recursive-descent shell analyzer tracking pipefail across reachable paths."""

    SEPARATORS = {';', '\n', '&', '&&', '||', '|', '|&', ')', ';;', ';&', ';;&'}
    TERMINATORS = {'break', 'continue', 'return', 'exit'}

    def __init__(self, lexer, base, depth=0, guard=True):
        self.stream = _ShellStream(lexer)
        self.base = Path(base)
        self.depth = depth
        self.guard = guard
        self.problem = None
        self.loop_transfers = []
        self.pending_heredoc_checks = []

    def peek(self, offset=0):
        return self.stream.peek(offset)

    def pop(self):
        token = self.stream.pop()
        if token is not None and token.kind == 'op' and token.op == '\n':
            self._flush_deferred()
        return token

    def _describe(self, token):
        if token is None:
            return 'end of input'
        if token.kind == 'word':
            return repr(token.value)
        if token.kind == 'op':
            return repr(token.op)
        return 'redirection ' + repr(token.op)

    def _is_kw(self, token, value):
        return (token is not None and token.kind == 'word' and token.value == value
                and not token.quoted and not token.dynamic)

    def mark_unsafe(self, reason, reachable):
        if self.guard and reachable and self.problem is None:
            self.problem = reason

    def _flush_deferred(self):
        pending = self.pending_heredoc_checks
        self.pending_heredoc_checks = []
        for callback in pending:
            callback()

    def _record_loop_transfer(self, state):
        if self.loop_transfers:
            self.loop_transfers[-1].append(state)

    def check_text(self, text, initial_state, reachable):
        if not self.guard or not reachable:
            return initial_state
        if self.depth >= SHELL_DEPTH_LIMIT:
            self.mark_unsafe('shell nesting exceeds the pipefail guard depth limit', reachable)
            return initial_state
        try:
            nested = _ShellParser(_ShellLexer(text, self.base, self.depth + 1),
                                  self.base, self.depth + 1, guard=True)
            problem, final_state = nested.parse_program(bool(initial_state))
        except (_ShellSyntaxError, ValueError) as exc:
            self.mark_unsafe('cannot verify nested shell body: ' + str(exc), reachable)
            return initial_state
        if problem:
            self.mark_unsafe(problem, reachable)
        return final_state

    def parse_program(self, initial_state):
        state, _ = self.parse_list(initial_state, True)
        self._flush_deferred()
        token = self.peek()
        if token is not None:
            raise _ShellSyntaxError('unexpected shell token ' + self._describe(token))
        return self.problem, state

    def analyze_word(self, token, state, reachable):
        if not self.guard or not reachable or token.kind != 'word':
            return
        for inner in token.subs:
            self.check_text(inner, state, reachable)

    def parse_list(self, state, reachable=True, stop_words=frozenset(), stop_ops=frozenset()):
        entry_state = state
        last_outcome = 'success' if reachable else 'unknown'
        active = reachable
        terminal = None
        terminal_state = state
        while True:
            token = self.peek()
            while token is not None and token.kind == 'op' and token.op in (';', '\n'):
                self.pop()
                token = self.peek()
            if token is None:
                break
            if token.kind == 'op' and token.op in stop_ops:
                break
            if (token.kind == 'word' and token.value in stop_words
                    and not token.quoted and not token.dynamic):
                break
            if not active:
                self.parse_and_or(state, False, stop_words, stop_ops)
                token = self.peek()
                if token is not None and token.kind == 'op' and token.op == '&':
                    self.pop()
                    continue
                if token is not None and token.kind == 'op' and token.op in (';', '\n'):
                    self.pop()
                    continue
                if token is None:
                    break
                if token.kind == 'op' and token.op in stop_ops:
                    break
                if (token.kind == 'word' and token.value in stop_words
                        and not token.quoted and not token.dynamic):
                    break
                raise _ShellSyntaxError('unexpected shell token ' + self._describe(token))
            before = state
            state, outcome = self.parse_and_or(state, True, stop_words, stop_ops)
            last_outcome = outcome
            token = self.peek()
            if token is not None and token.kind == 'op' and token.op == '&':
                self.pop()
                state = before
                continue
            if outcome in self.TERMINATORS:
                terminal = outcome
                terminal_state = state
                active = False
                continue
            if token is not None and token.kind == 'op' and token.op in (';', '\n'):
                self.pop()
                continue
            if token is None:
                break
            if token.kind == 'op' and token.op in stop_ops:
                break
            if (token.kind == 'word' and token.value in stop_words
                    and not token.quoted and not token.dynamic):
                break
            raise _ShellSyntaxError('unexpected shell token ' + self._describe(token))
        if terminal is not None:
            return terminal_state, terminal
        if not reachable:
            return entry_state, 'unknown'
        return state, last_outcome

    def parse_and_or(self, state, reachable, stop_words, stop_ops):
        state, outcome = self.parse_pipeline(state, reachable, stop_words, stop_ops)
        while True:
            token = self.peek()
            if token is None or token.kind != 'op' or token.op not in ('&&', '||'):
                return state, outcome
            operator = token.op
            self.pop()
            left_state = state
            if outcome in self.TERMINATORS:
                self.parse_pipeline(left_state, False, stop_words, stop_ops)
                continue
            if operator == '&&':
                if outcome == 'failure':
                    self.parse_pipeline(left_state, False, stop_words, stop_ops)
                    continue
                if outcome == 'success':
                    state, outcome = self.parse_pipeline(left_state, reachable, stop_words, stop_ops)
                    continue
                right_state, right_outcome = self.parse_pipeline(left_state, reachable, stop_words, stop_ops)
                if reachable and right_outcome in self.TERMINATORS:
                    self._record_loop_transfer(right_state)
                    state = left_state
                    outcome = 'unknown'
                else:
                    state = left_state and right_state
                    outcome = 'unknown'
                continue
            if outcome == 'success':
                self.parse_pipeline(left_state, False, stop_words, stop_ops)
                continue
            if outcome == 'failure':
                state, outcome = self.parse_pipeline(left_state, reachable, stop_words, stop_ops)
                continue
            right_state, right_outcome = self.parse_pipeline(left_state, reachable, stop_words, stop_ops)
            if reachable and right_outcome in self.TERMINATORS:
                self._record_loop_transfer(right_state)
                state = left_state
                outcome = 'unknown'
            else:
                state = left_state and right_state
                outcome = 'unknown'

    def parse_pipeline(self, state, reachable, stop_words, stop_ops):
        negate = False
        while True:
            token = self.peek()
            if self._is_kw(token, '!'):
                self.pop()
                negate = not negate
                continue
            if self._is_kw(token, 'time'):
                self.pop()
                if self._is_kw(self.peek(), '-p'):
                    self.pop()
                continue
            break
        entry_state = state
        first_state, outcome = self.parse_command(entry_state, reachable, stop_words, stop_ops)
        stages = [outcome]
        pipes = 0
        while True:
            token = self.peek()
            if token is None or token.kind != 'op' or token.op not in ('|', '|&'):
                break
            pipes += 1
            self.pop()
            if reachable and not entry_state:
                self.mark_unsafe('Shell pipeline without pipefail can swallow a failing exit code', reachable)
            _, stage_outcome = self.parse_command(entry_state, reachable, stop_words, stop_ops)
            stages.append(stage_outcome)
        if pipes:
            if entry_state:
                if any(item == 'failure' for item in stages):
                    outcome = 'failure'
                elif any(item not in ('success', 'failure') for item in stages):
                    outcome = 'unknown'
                else:
                    outcome = 'success'
            else:
                outcome = 'unknown'
            state = entry_state
        else:
            state = first_state
        if negate:
            outcome = {'success': 'failure', 'failure': 'success'}.get(outcome, 'unknown')
        return state, outcome

    def parse_command(self, state, reachable, stop_words, stop_ops):
        token = self.peek()
        if token is None:
            return state, 'success'
        if token.kind == 'op':
            if token.op == '(':
                self.pop()
                inner_state, inner_outcome = self.parse_list(state, reachable, stop_ops={')'})
                if self.peek() is None or self.peek().kind != 'op' or self.peek().op != ')':
                    raise _ShellSyntaxError('unterminated subshell in shell body')
                self.pop()
                return state, inner_outcome
            raise _ShellSyntaxError('unexpected shell operator ' + repr(token.op))
        if token.kind == 'redir':
            return self.parse_simple(state, reachable, stop_words, stop_ops)
        if not token.quoted and not token.dynamic:
            name = token.value
            if name == 'if':
                return self.parse_if(state, reachable)
            if name == 'case':
                return self.parse_case(state, reachable)
            if name in ('while', 'until'):
                return self.parse_while(state, reachable, name)
            if name in ('for', 'select'):
                return self.parse_for(state, reachable, name)
            if name == '{':
                self.pop()
                inner_state, inner_outcome = self.parse_list(state, reachable, stop_words={'}'})
                if not self._is_kw(self.peek(), '}'):
                    raise _ShellSyntaxError('unterminated brace group in shell body')
                self.pop()
                return inner_state, inner_outcome
            if name == 'function':
                self.pop()
                if self.peek() is not None and self.peek().kind == 'word':
                    self.pop()
                if self.peek() is not None and self.peek().kind == 'op' and self.peek().op == '(':
                    self.pop()
                    if self.peek() is not None and self.peek().kind == 'op' and self.peek().op == ')':
                        self.pop()
                if self.peek() is not None:
                    self.parse_command(state, reachable, stop_words, stop_ops)
                return state, 'success'
            if name == '[[':
                self.pop()
                while True:
                    current = self.peek()
                    if current is None:
                        raise _ShellSyntaxError('unterminated [[ ]] conditional in shell body')
                    self.pop()
                    if self._is_kw(current, ']]'):
                        break
                    if current.kind == 'word':
                        self.analyze_word(current, state, reachable)
                return state, 'unknown'
            if name in ('then', 'do', 'done', 'esac', 'fi', 'else', 'elif', '}'):
                raise _ShellSyntaxError('unexpected shell keyword ' + repr(name))
            if (re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', name)
                    and self.peek(1) is not None and self.peek(1).kind == 'op' and self.peek(1).op == '('
                    and self.peek(2) is not None and self.peek(2).kind == 'op' and self.peek(2).op == ')'):
                self.pop()
                self.pop()
                self.pop()
                if self.peek() is not None:
                    self.parse_command(state, reachable, stop_words, stop_ops)
                return state, 'success'
        return self.parse_simple(state, reachable, stop_words, stop_ops)

    def parse_if(self, state, reachable):
        self.pop()
        cond_state, cond_outcome = self.parse_list(state, reachable, stop_words={'then'})
        if not self._is_kw(self.peek(), 'then'):
            raise _ShellSyntaxError('if condition missing then')
        self.pop()
        paths = []
        guaranteed = False
        fall_possible = reachable
        branch_reach = (reachable and cond_outcome not in ('failure',)
                        and cond_outcome not in self.TERMINATORS)
        then_state, then_outcome = self.parse_list(cond_state if branch_reach else state, branch_reach,
                                                   stop_words={'elif', 'else', 'fi'})
        if branch_reach:
            paths.append((then_state, then_outcome))
            if cond_outcome == 'success':
                guaranteed = True
                fall_possible = False
        if reachable and cond_outcome in self.TERMINATORS:
            paths.append((cond_state, cond_outcome))
            fall_possible = False
        last_state = cond_state
        while self._is_kw(self.peek(), 'elif'):
            self.pop()
            elif_reach = reachable and fall_possible and not guaranteed
            elif_input = last_state if elif_reach else state
            elif_cond_state, elif_outcome = self.parse_list(elif_input, elif_reach, stop_words={'then'})
            if not self._is_kw(self.peek(), 'then'):
                raise _ShellSyntaxError('elif condition missing then')
            self.pop()
            if elif_reach:
                last_state = elif_cond_state
            elif_branch_reach = (elif_reach and elif_outcome != 'failure'
                                 and elif_outcome not in self.TERMINATORS)
            elif_state, elif_branch_outcome = self.parse_list(
                elif_cond_state if elif_branch_reach else elif_input, elif_branch_reach,
                stop_words={'elif', 'else', 'fi'})
            if elif_branch_reach:
                paths.append((elif_state, elif_branch_outcome))
                if elif_outcome == 'success':
                    guaranteed = True
                    fall_possible = False
            if elif_reach and elif_outcome in self.TERMINATORS:
                paths.append((elif_cond_state, elif_outcome))
                fall_possible = False
        if self._is_kw(self.peek(), 'else'):
            self.pop()
            else_reach = reachable and fall_possible and not guaranteed
            else_state, else_outcome = self.parse_list(last_state if else_reach else state, else_reach,
                                                       stop_words={'fi'})
            if else_reach:
                paths.append((else_state, else_outcome))
                fall_possible = False
        if not self._is_kw(self.peek(), 'fi'):
            raise _ShellSyntaxError('if statement missing fi')
        self.pop()
        if not reachable:
            return state, 'unknown'
        if fall_possible and not guaranteed:
            paths.append((last_state, 'unknown'))
        if not paths:
            return state, 'unknown'
        result_state = True
        for path_state, _ in paths:
            result_state = result_state and path_state
        outcomes = {outcome for _, outcome in paths}
        outcome = next(iter(outcomes)) if len(outcomes) == 1 and next(iter(outcomes)) in self.TERMINATORS else 'unknown'
        return result_state, outcome

    def _case_pattern_match(self, token, subject):
        if token.dynamic:
            return 'maybe'
        if token.glob:
            if token.pattern is None:
                return 'maybe'
            try:
                return 'yes' if re.fullmatch(token.pattern, subject, re.DOTALL) else 'no'
            except re.error:
                return 'maybe'
        return 'yes' if token.value == subject else 'no'

    @staticmethod
    def _case_default(token):
        return (not token.dynamic and token.glob and token.value == '*'
                and token.pattern == '.*')

    def parse_case(self, state, reachable):
        self.pop()
        subject_parts = []
        subject_dynamic = False
        while True:
            token = self.peek()
            if token is None:
                raise _ShellSyntaxError('unterminated case statement in shell body')
            if self._is_kw(token, 'in'):
                self.pop()
                break
            if token.kind == 'word':
                self.pop()
                self.analyze_word(token, state, reachable)
                subject_parts.append(token)
                if token.dynamic or token.glob or '$' in token.value or '`' in token.value:
                    subject_dynamic = True
                continue
            if token.kind == 'op' and token.op in ('\n', ';'):
                self.pop()
                continue
            raise _ShellSyntaxError('unsupported case subject token ' + self._describe(token))
        subject = None
        if len(subject_parts) == 1 and not subject_dynamic:
            subject = subject_parts[0].value
        entry_state = state
        covered = False
        still_possible = True
        force_next = False
        carry_state = None
        branch_results = []
        while True:
            while True:
                token = self.peek()
                if token is None:
                    raise _ShellSyntaxError('unterminated case statement in shell body')
                if token.kind == 'op' and token.op in ('\n', ';'):
                    self.pop()
                    continue
                break
            if self._is_kw(self.peek(), 'esac'):
                self.pop()
                break
            if self.peek().kind == 'op' and self.peek().op == '(':
                self.pop()
            patterns = []
            while True:
                token = self.peek()
                if token is None:
                    raise _ShellSyntaxError('unterminated case pattern in shell body')
                if token.kind == 'op' and token.op == ')':
                    self.pop()
                    break
                if self._is_kw(token, 'esac'):
                    raise _ShellSyntaxError('case pattern missing closing parenthesis')
                if token.kind == 'word':
                    self.pop()
                    self.analyze_word(token, entry_state, reachable)
                    patterns.append(token)
                    continue
                if token.kind == 'op' and token.op == '|':
                    self.pop()
                    continue
                raise _ShellSyntaxError('unexpected case pattern token ' + self._describe(token))
            if not patterns:
                raise _ShellSyntaxError('empty case pattern list')
            branch_reach = reachable and force_next
            if reachable and not force_next:
                if subject is not None:
                    if still_possible:
                        statuses = [self._case_pattern_match(token, subject) for token in patterns]
                        branch_reach = any(status in ('yes', 'maybe') for status in statuses)
                        if any(status == 'yes' for status in statuses):
                            still_possible = False
                    else:
                        branch_reach = False
                elif not covered:
                    branch_reach = True
                    if any(self._case_default(token) for token in patterns):
                        covered = True
            start_state = carry_state if (carry_state is not None and branch_reach) else entry_state
            body_state, body_outcome = self.parse_list(start_state, branch_reach,
                                                       stop_words={'esac'},
                                                       stop_ops={';;', ';&', ';;&'})
            if branch_reach:
                branch_results.append(body_state)
            token = self.peek()
            if token is not None and token.kind == 'op' and token.op in (';;', ';&', ';;&'):
                operator = token.op
                self.pop()
                if operator == ';&':
                    force_next = True
                    carry_state = body_state if branch_reach else carry_state
                elif operator == ';;&':
                    force_next = False
                    if branch_reach:
                        carry_state = body_state
                        if subject is not None:
                            still_possible = True
                        else:
                            covered = False
                else:
                    force_next = False
                    carry_state = None
            else:
                force_next = False
                carry_state = None
                if not self._is_kw(self.peek(), 'esac'):
                    raise _ShellSyntaxError('case branch missing terminator before ' + self._describe(self.peek()))
        if not reachable:
            return state, 'unknown'
        fallthrough = still_possible if subject is not None else not covered
        candidates = list(branch_results)
        if fallthrough:
            candidates.append(entry_state)
        if not candidates:
            return entry_state, 'unknown'
        result_state = True
        for candidate in candidates:
            result_state = result_state and candidate
        return result_state, 'unknown'

    def parse_while(self, state, reachable, keyword):
        self.pop()
        cond_state, cond_outcome = self.parse_list(state, reachable, stop_words={'do'})
        if not self._is_kw(self.peek(), 'do'):
            raise _ShellSyntaxError(keyword + ' condition missing do')
        self.pop()
        if keyword == 'while':
            never = cond_outcome == 'failure'
            guaranteed = cond_outcome == 'success'
        else:
            never = cond_outcome == 'success'
            guaranteed = cond_outcome == 'failure'
        body_reach = reachable and not never
        self.loop_transfers.append([])
        body_state, _ = self.parse_list(cond_state if body_reach else state, body_reach, stop_words={'done'})
        transfers = self.loop_transfers.pop()
        if not self._is_kw(self.peek(), 'done'):
            raise _ShellSyntaxError(keyword + ' loop missing done')
        self.pop()
        if not reachable:
            return state, 'unknown'
        candidates = []
        if never:
            candidates.append(cond_state)
        elif guaranteed:
            candidates.append(body_state)
            candidates.extend(transfers)
        else:
            candidates.append(cond_state)
            candidates.append(body_state)
            candidates.extend(transfers)
        result_state = True
        for candidate in candidates:
            result_state = result_state and candidate
        return result_state, 'unknown'

    def parse_for(self, state, reachable, keyword):
        self.pop()
        in_list = False
        literal_items = 0
        ambiguous = False
        while True:
            token = self.peek()
            if token is None:
                raise _ShellSyntaxError(keyword + ' loop missing do')
            if self._is_kw(token, 'do'):
                break
            if token.kind == 'word':
                self.pop()
                if self._is_kw(token, 'in') and not in_list:
                    in_list = True
                elif in_list:
                    self.analyze_word(token, state, reachable)
                    if token.dynamic or token.glob or '$' in token.value or '`' in token.value:
                        ambiguous = True
                    else:
                        literal_items += 1
                else:
                    self.analyze_word(token, state, reachable)
                continue
            if token.kind == 'op' and token.op in (';', '\n'):
                self.pop()
                continue
            raise _ShellSyntaxError('unsupported ' + keyword + ' loop header')
        self.pop()
        guaranteed = keyword == 'for' and in_list and literal_items > 0 and not ambiguous
        self.loop_transfers.append([])
        body_state, _ = self.parse_list(state, reachable, stop_words={'done'})
        transfers = self.loop_transfers.pop()
        if not self._is_kw(self.peek(), 'done'):
            raise _ShellSyntaxError(keyword + ' loop missing done')
        self.pop()
        if not reachable:
            return state, 'unknown'
        candidates = [body_state] if guaranteed else [state, body_state]
        candidates.extend(transfers)
        result_state = True
        for candidate in candidates:
            result_state = result_state and candidate
        return result_state, 'unknown'

    def _consume_array_assignment(self, state, reachable):
        self.pop()
        depth = 1
        while True:
            token = self.peek()
            if token is None:
                raise _ShellSyntaxError('unterminated array assignment in shell body')
            if token.kind == 'op' and token.op == '(':
                depth += 1
                self.pop()
                continue
            if token.kind == 'op' and token.op == ')':
                depth -= 1
                self.pop()
                if depth == 0:
                    return
                continue
            self.pop()
            if token.kind == 'word':
                self.analyze_word(token, state, reachable)

    def _check_shell_stdin(self, redirs, nested_pipefail, state, reachable):
        payloads = []
        for redir in redirs:
            op = redir['op']
            if op == '<<<':
                target = redir['target']
                if target.dynamic or target.glob or '$' in target.value or '`' in target.value:
                    self.mark_unsafe('Shell here-string input cannot be verified statically', reachable)
                    return
                payloads.append(target.value)
            elif op in ('<<', '<<-'):
                token = redir['token']
                if token.body is None:
                    self.mark_unsafe('Shell here-document body unavailable for pipefail guard', reachable)
                    return
                payloads.append(token.body)
            elif op == '<':
                target = redir['target']
                if (target.dynamic or target.glob or '$' in target.value or '`' in target.value
                        or '<(' in target.value or '>(' in target.value
                        or _special_input_path(target.value)):
                    self.mark_unsafe('Shell input file path cannot be verified statically', reachable)
                    return
                path = Path(target.value)
                if not path.is_absolute():
                    path = self.base / path
                try:
                    payloads.append(path.read_text(encoding='utf-8', errors='replace'))
                except OSError:
                    self.mark_unsafe('Shell input file cannot be read for pipefail guard: ' + str(path), reachable)
                    return
        if not payloads:
            self.mark_unsafe('Shell invocation reads commands from stdin; cannot verify pipefail statically',
                             reachable)
            return
        for payload in payloads:
            self.check_text(payload, nested_pipefail, reachable)

    def parse_simple(self, state, reachable, stop_words, stop_ops):
        args = []
        redirs = []
        while True:
            token = self.peek()
            if token is None:
                break
            if token.kind == 'redir':
                self.pop()
                op = token.op
                if op in ('<<', '<<-'):
                    redirs.append({'op': op, 'token': token})
                    continue
                target = self.peek()
                if target is None or target.kind != 'word':
                    raise _ShellSyntaxError('shell redirection ' + op + ' needs a target word')
                self.pop()
                self.analyze_word(target, state, reachable)
                redirs.append({'op': op, 'target': target, 'token': token})
                continue
            if token.kind == 'op' and token.op in self.SEPARATORS:
                break
            if token.kind == 'word':
                if (not args and token.value in stop_words
                        and not token.quoted and not token.dynamic):
                    break
                self.pop()
                self.analyze_word(token, state, reachable)
                if (re.match(r'^[A-Za-z_][A-Za-z0-9_]*(\+)?=', token.value)
                        and not token.quoted and self.peek() is not None
                        and self.peek().kind == 'op' and self.peek().op == '('):
                    self._consume_array_assignment(state, reachable)
                    args.append(token)
                    continue
                args.append(token)
                continue
            break
        if not self.guard or not reachable:
            return state, 'unknown'
        # Outer heredoc expansion substitutions are analyzed even when a shell receives the body.
        heredoc_deferred = False
        for redir in redirs:
            if redir['op'] in ('<<', '<<-'):
                token = redir['token']
                if token.body is None:
                    heredoc_deferred = True
                elif not token.body_quoted:
                    for inner in token.body_subs or []:
                        self.check_text(inner, state, reachable)
        while args and re.match(r'^[A-Za-z_][A-Za-z0-9_]*(\+)?=', args[0].value) and not args[0].quoted:
            args.pop(0)
        if not args:
            if heredoc_deferred:
                self.pending_heredoc_checks.append(
                    lambda redirs=redirs, state=state, reachable=reachable:
                    self._check_deferred_heredoc_subs(redirs, state, reachable))
            return state, 'success'
        entries = [(token.value, token.dynamic or token.glob) for token in args]
        try:
            unwrapped = _unwrap_command(entries, allow_builtin=True)
        except ValueError as exc:
            self.mark_unsafe(str(exc), reachable)
            return state, 'unknown'
        if not unwrapped:
            if heredoc_deferred:
                self.pending_heredoc_checks.append(
                    lambda redirs=redirs, state=state, reachable=reachable:
                    self._check_deferred_heredoc_subs(redirs, state, reachable))
            return state, 'success'
        first_value = unwrapped[0][0]
        first_name = Path(first_value).name
        is_shell = first_name in SHELLS
        shell_path = None
        if not is_shell and not unwrapped[0][1] and not _special_input_path(first_value):
            candidate = Path(first_value)
            if not candidate.is_absolute():
                candidate = self.base / candidate
            if candidate.is_file():
                try:
                    shebang = _shebang_shell_args(candidate)
                except ValueError as exc:
                    self.mark_unsafe(str(exc), reachable)
                    return state, 'unknown'
                if shebang is not None:
                    is_shell = True
                    shell_args = shebang
                    shell_path = str(candidate)
        if is_shell:
            if shell_path is None:
                shell_args = unwrapped[1:]
            try:
                nested_pipefail, nested_command, nested_script, stdin_mode, help_version = _shell_parse(shell_args)
            except ValueError as exc:
                self.mark_unsafe(str(exc), reachable)
                return state, 'unknown'
            if nested_command is not None:
                command_value, command_dynamic = nested_command
                if command_dynamic or '$' in command_value or '`' in command_value:
                    self.mark_unsafe('Nested shell command body contains unexpanded substitutions; '
                                     'cannot verify pipefail statically', reachable)
                else:
                    self.check_text(command_value, nested_pipefail, reachable)
                return state, 'unknown'
            if nested_script is not None:
                script_value, script_dynamic = nested_script
                if (script_dynamic or '$' in script_value or '`' in script_value
                        or '<(' in script_value or '>(' in script_value
                        or _special_input_path(script_value)):
                    self.mark_unsafe('Nested shell script path or process substitution cannot be read '
                                     'for pipefail guard', reachable)
                else:
                    path = Path(script_value)
                    if not path.is_absolute():
                        path = self.base / path
                    try:
                        if not path.is_file():
                            raise OSError('not a regular file')
                        content = path.read_text(encoding='utf-8', errors='replace')
                    except OSError:
                        self.mark_unsafe('Nested shell script cannot be read: ' + str(path), reachable)
                    else:
                        self.check_text(content, nested_pipefail, reachable)
                return state, 'unknown'
            if help_version:
                return state, 'unknown'
            if any(redir['op'] in ('<<', '<<-') and redir['token'].body is None for redir in redirs):
                self.pending_heredoc_checks.append(
                    lambda redirs=redirs, nested_pipefail=nested_pipefail, state=state,
                    reachable=reachable: self._check_shell_stdin(
                        redirs, nested_pipefail, state, reachable))
                return state, 'unknown'
            self._check_shell_stdin(redirs, nested_pipefail, state, reachable)
            return state, 'unknown'
        values = [entry[0] for entry in unwrapped]
        command = values[0]
        if command in ('true', ':'):
            return state, 'success'
        if command == 'false':
            return state, 'failure'
        if command == 'set':
            enabled = _set_enables_pipefail(values[1:])
            if enabled is not None:
                state = enabled
            return state, 'success'
        if command in ('.', 'source'):
            if len(values) < 2:
                return state, 'success'
            path_text = values[1]
            if ('$' in path_text or '`' in path_text or unwrapped[1][1]
                    or '<(' in path_text or '>(' in path_text or _special_input_path(path_text)):
                self.mark_unsafe('Dot-sourced shell path cannot be resolved statically', reachable)
                return state, 'unknown'
            path = Path(path_text)
            if not path.is_absolute():
                path = self.base / path
            try:
                if not path.is_file():
                    raise OSError('not a regular file')
                content = path.read_text(encoding='utf-8', errors='replace')
            except OSError:
                self.mark_unsafe('Dot-sourced shell file cannot be read for pipefail guard: ' + str(path),
                                 reachable)
                return state, 'unknown'
            final_state = self.check_text(content, state, reachable)
            return final_state, 'unknown'
        if command == 'eval':
            joined = ' '.join(values[1:])
            if not joined.strip():
                return state, 'success'
            if (any(entry[1] for entry in unwrapped[1:]) or '$' in joined or '`' in joined
                    or '<(' in joined or '>(' in joined):
                self.mark_unsafe('eval body contains unexpanded substitutions; cannot verify pipefail statically',
                                 reachable)
                return state, 'unknown'
            final_state = self.check_text(joined, state, reachable)
            return final_state, 'unknown'
        if command in self.TERMINATORS:
            self._record_loop_transfer(state)
            return state, command
        return state, 'unknown'

    def _check_deferred_heredoc_subs(self, redirs, state, reachable):
        for redir in redirs:
            if redir['op'] in ('<<', '<<-'):
                token = redir['token']
                if token.body is not None and not token.body_quoted:
                    for inner in token.body_subs or []:
                        self.check_text(inner, state, reachable)


def _set_enables_pipefail(args):
    """Whether a `set` option list turns pipefail on (or off); None when absent."""
    result = None
    index = 0
    while index < len(args):
        item = args[index]
        if item == '--':
            break
        if item in ('-o', '+o') and index + 1 < len(args):
            if args[index + 1] == 'pipefail':
                result = item == '-o'
            index += 2
            continue
        if item.startswith(('-', '+')) and len(item) > 1 and not item.startswith('--'):
            cluster = item[1:]
            if 'o' in cluster:
                marker = item[0]
                position = cluster.index('o')
                rest = cluster[position + 1:]
                if rest:
                    if rest == 'pipefail':
                        result = marker == '-'
                    index += 1
                    continue
                if index + 1 < len(args):
                    if args[index + 1] == 'pipefail':
                        result = marker == '-'
                    index += 2
                    continue
        index += 1
    return result


def _shell_pipeline_problem_text(text, initial_pipefail, base):
    try:
        parser = _ShellParser(_ShellLexer(text, base, 0), base, 0, guard=True)
        problem, _ = parser.parse_program(bool(initial_pipefail))
    except (_ShellSyntaxError, ValueError) as exc:
        return 'Shell pipefail guard cannot verify shell body: ' + str(exc)
    return problem


def shell_pipeline_problem(argv, base=None):
    """A shell pipeline without pipefail can hide a failing stage behind its last command."""
    if not argv:
        return None
    base = Path(base) if base is not None else Path.cwd()

    def guard_message(detail):
        if 'pipefail' not in detail:
            detail = 'Shell pipefail guard refused: ' + detail
        if 'use bash -o pipefail -c' not in detail:
            detail += '; use bash -o pipefail -c ...'
        return detail

    try:
        shell_args = _shell_invocation(argv, base)
    except ValueError as exc:
        return guard_message(str(exc))
    if shell_args is None:
        return None
    try:
        pipefail, command, script, stdin_mode, help_version = _shell_parse(shell_args)
    except ValueError as exc:
        return guard_message(str(exc))
    if command is not None:
        value, dynamic = command
        if dynamic:
            return guard_message('Shell -c body cannot be resolved statically')
        problem = _shell_pipeline_problem_text(value, pipefail, base)
        return guard_message(problem) if problem else None
    if script is not None:
        value, dynamic = script
        if (dynamic or '$' in value or '`' in value or '<(' in value or '>(' in value
                or _special_input_path(value)):
            return guard_message('Shell script path cannot be read statically')
        path = Path(value)
        if not path.is_absolute():
            path = base / path
        try:
            if not path.is_file():
                raise OSError('not a regular file')
            text = path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            return guard_message('Shell script cannot be read: ' + str(path))
        problem = _shell_pipeline_problem_text(text, pipefail, base)
        return guard_message(problem) if problem else None
    if help_version:
        return None
    return guard_message('Shell invocation reads commands from stdin; cannot verify pipefail statically')
def verify_check(result_path, repo, tree, head_value=None, require_pipefail=False):
    """Verify a captured run result against the current tree and optional commit."""
    result_path = Path(result_path)
    result = json.loads(result_path.read_text())
    if require_pipefail:
        argv = result.get('argv')
        if (not isinstance(argv, list) or not argv
                or any(not isinstance(item, str) for item in argv)):
            raise ValueError('Check result argv must be a non-empty list of strings for pipefail verification')
        problem = shell_pipeline_problem(argv, result.get('cwd') or repo)
        if problem:
            raise ValueError(problem)
    if result['exit_code'] != 0 or result['tree_before'] != tree or result['tree_after'] != tree:
        raise ValueError('Failed or stale verification check')
    if head_value is not None and result.get('head') != head_value:
        raise ValueError('Stale verification check commit; re-run checks on the current HEAD')
    if result['output_sha256'] != sha(result_path.parent / 'output.log'):
        raise ValueError('Check output changed')
    return result


def code_tree(repo):
    """Use an alternate index; Git stores objects, but no refs/index are changed."""
    with tempfile.TemporaryDirectory(prefix='workflow-index-') as temp:
        env = os.environ.copy()
        env['GIT_INDEX_FILE'] = str(Path(temp) / 'index')
        # Start with staged files too, including explicitly force-added ignored files.
        real_index = Path(git(repo, 'rev-parse', '--git-path', 'index'))
        if not real_index.is_absolute():
            real_index = Path(repo) / real_index
        if real_index.exists():
            shutil.copyfile(real_index, env['GIT_INDEX_FILE'])
        else:
            git(repo, 'read-tree', 'HEAD', env=env)
        git(repo, 'add', '-A', '--', '.', env=env)
        return git(repo, 'write-tree', env=env)


def outside_repo(repo, out):
    root = Path(git(repo, 'rev-parse', '--show-toplevel')).resolve()
    if Path(out).resolve().is_relative_to(root):
        raise ValueError('Evidence output must be outside the repository')
    return root


def volatile(path):
    """Temp directories are periodically purged; durable records cannot live there."""
    if os.environ.get('PERSONAL_CODING_ALLOW_VOLATILE_RECORD') == '1':
        return False
    resolved = Path(path).resolve()
    roots = {Path('/tmp').resolve(), Path('/var/tmp').resolve(), Path(tempfile.gettempdir()).resolve()}
    return any(root == resolved or root in resolved.parents for root in roots)


def snapshot(repo, base, out):
    repo = outside_repo(repo, out)
    base = git(repo, 'rev-parse', '--verify', base + '^{commit}')
    tree = code_tree(repo)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    patch = subprocess.check_output(['git', '-C', str(repo), 'diff', '--binary', base, tree, '--'])
    (out / 'review.patch').write_bytes(patch)
    write_json(out / 'snapshot.json', {
        'base': base, 'head': git(repo, 'rev-parse', 'HEAD'), 'tree': tree,
        'patch_sha256': sha(out / 'review.patch'), 'empty': not bool(patch),
        'review_command': ['git', 'diff', '--binary', base, tree, '--'],
    })
    return 0


def run_check(repo, out, argv, require_pipefail=False):
    repo = outside_repo(repo, out)
    if not argv:
        raise ValueError('A command is required after --')
    if require_pipefail:
        problem = shell_pipeline_problem(argv, repo)
        if problem:
            raise ValueError(problem)
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    before = code_tree(repo)
    start = time.time()
    # No shell wrapper: capture the command status rather than tail/tee status.
    with (out / 'output.log').open('wb') as log:
        try:
            process = subprocess.run(argv, cwd=repo, stdout=log, stderr=subprocess.STDOUT)
            status = process.returncode
        except OSError as exc:
            log.write(str(exc).encode())
            status = 127
    after = code_tree(repo)
    write_json(out / 'result.json', {
        'argv': argv, 'cwd': str(repo), 'head': git(repo, 'rev-parse', 'HEAD'),
        'tree_before': before, 'tree_after': after, 'exit_code': status,
        'started_at': start, 'duration_seconds': time.time() - start,
        'output_sha256': sha(out / 'output.log'),
    })
    print(str(out / 'result.json'))
    return status if status >= 0 else 128 - status


def archive(out, files):
    files = [Path(p).resolve() for p in files]
    if not files or len({p.name for p in files}) != len(files) or any(p.name == 'manifest.json' for p in files):
        raise ValueError('Archive needs files with distinct names, excluding manifest.json')
    payload = {p.name: p.read_bytes() for p in files}
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    for name, data in payload.items():
        (out / name).write_bytes(data)
    write_json(out / 'manifest.json', {name: sha(out / name) for name in payload})
    return 0


def verify_archive(out):
    out = Path(out)
    manifest = json.loads((out / 'manifest.json').read_text())
    if not manifest:
        raise ValueError('Empty archive manifest')
    for name, expected in manifest.items():
        if Path(name).name != name or sha(out / name) != expected:
            raise ValueError('Archive hash mismatch: ' + name)
    print('ARCHIVE_HASHES_VALID')
    return 0


def artifact(path):
    return {'path': str(Path(path).resolve()), 'sha256': sha(path)}


def component(args):
    if args.mode == 'degraded' and not args.reason:
        raise ValueError('Degradation requires an observed restriction or absence reason')
    if args.mode != 'degraded' and not args.skill:
        raise ValueError('A component source is required for native/read/reuse modes')
    out = Path(args.out).resolve()
    proof = Path(args.proof).read_bytes()
    if not proof.strip():
        raise ValueError('Execution proof must be nonempty')
    sources = [Path(p).resolve() for p in ([args.skill] if args.skill else []) + args.file]
    data = [(p, p.read_bytes()) for p in sources]
    out.mkdir(parents=True, exist_ok=False)
    (out / 'execution.md').write_bytes(proof)
    captured = []
    for index, (source, content) in enumerate(data):
        target = out / (str(index) + '-' + source.name)
        target.write_bytes(content)
        captured.append({'origin': str(source), 'path': target.name, 'sha256': sha(target)})
    write_json(out / 'component.json', {
        'name': args.name, 'mode': args.mode, 'adaptation': args.adaptation,
        'reason': args.reason, 'sources': captured,
        'evidence': {'path': 'execution.md', 'sha256': sha(out / 'execution.md')},
        'attestation': 'caller-declared; hash capture does not prove execution',
    })
    return 0


def resolve_file(parent, value):
    path = Path(value)
    return path if path.is_absolute() else parent / path


def verify_artifact(parent, value):
    path = resolve_file(parent, value['path'])
    if not path.is_file() or not path.stat().st_size or sha(path) != value['sha256']:
        raise ValueError('Missing, empty or changed evidence: ' + str(path))


def validate(record, repo):
    path = Path(record).resolve()
    parent = path.parent
    task = json.loads(path.read_text())
    independent_required = task.get('independent_required', True)
    if type(independent_required) is not bool:
        raise ValueError('independent_required must be a boolean')
    reason = task.get('independence_reason', '')
    if not independent_required and (not isinstance(reason, str) or not reason.strip()):
        raise ValueError('Limited review requires an independence_reason')
    root = git(repo, 'rev-parse', '--show-toplevel')
    tree = code_tree(root)
    if task['tree'] != tree:
        raise ValueError('Current code tree differs from task evidence')
    if not task['conditions']:
        raise ValueError('At least one observable condition is required')
    for condition in task['conditions']:
        if condition.get('required', True):
            if condition['status'] != 'pass':
                raise ValueError('Required condition is unverified: ' + condition['id'])
            verify_artifact(parent, condition['evidence'])
    if not task['checks']:
        raise ValueError('At least one check record is required')
    for value in task['checks']:
        result_path = resolve_file(parent, value)
        result = json.loads(result_path.read_text())
        if result['exit_code'] != 0 or result['tree_before'] != tree or result['tree_after'] != tree:
            raise ValueError('Failed or stale check: ' + str(result_path))
        if sha(result_path.parent / 'output.log') != result['output_sha256']:
            raise ValueError('Check output hash mismatch')
    # Every triggered component belongs here, including reused or degraded stages.
    if not task['components']:
        raise ValueError('At least one component receipt is required')
    for value in task['components']:
        receipt_path = resolve_file(parent, value)
        receipt = json.loads(receipt_path.read_text())
        if not receipt['name'] or not receipt['adaptation']:
            raise ValueError('Component needs name and adaptation')
        if receipt['mode'] not in ('native', 'read', 'reuse', 'degraded'):
            raise ValueError('Invalid component mode')
        if receipt['mode'] == 'degraded':
            if not receipt['reason']:
                raise ValueError('Degradation requires a reason')
        elif not receipt['sources']:
            raise ValueError('Component needs source hashes')
        for source in receipt['sources']:
            verify_artifact(receipt_path.parent, source)
        verify_artifact(receipt_path.parent, receipt['evidence'])
    reviews = task['reviews']
    for axis in ('standards', 'spec'):
        matching = [r for r in reviews if r['axis'] == axis]
        if len(matching) != 1:
            raise ValueError('Exactly one review required for ' + axis)
        review = matching[0]
        if review['status'] != 'pass' or review['tree'] != tree:
            raise ValueError('Unresolved or stale review: ' + axis)
        if type(review['independent']) is not bool:
            raise ValueError('Review independence must be a boolean')
        if independent_required and review['independent'] is not True:
            raise ValueError('Independent review missing: ' + axis)
        verify_artifact(parent, review['evidence'])
    print('RECORD_VALID: declared evidence checks passed; semantic review remains agent responsibility')
    return 0


def add_evidence_parsers(sub, workflow=None):
    """Build the CLI surface: evidence commands plus workflow ledger commands when the module is given."""
    snap = sub.add_parser('snapshot', help='Capture full worktree diff without touching real index')
    snap.add_argument('--base', required=True,
                      help='Commit-ish the diff starts from; the task start or an explicit baseline, not always HEAD')
    snap.add_argument('--repo', default='.', help='Path to the project repository; needs an existing HEAD')
    snap.add_argument('--out', required=True,
                      help='New directory outside the repository for review.patch and snapshot.json')
    run = sub.add_parser('run', help='Save full output and original exit status')
    run.add_argument('--repo', default='.', help='Path to the project repository; needs an existing HEAD')
    run.add_argument('--out', required=True,
                     help='New directory outside the repository for output.log and result.json')
    run.add_argument('--version', type=int, choices=(1, 2), default=None,
                     help='Explicit workflow contract version for the check; only 2 enables the pipefail '
                          'pipeline guard. Omitted keeps v1 behavior')
    run.add_argument('argv', nargs=argparse.REMAINDER,
                     help='Command with its arguments to wrap, passed after --')
    arc = sub.add_parser('archive', help='Copy selected files to durable evidence with hashes')
    arc.add_argument('--out', required=True,
                     help='New durable directory outside the repository for manifest.json and the copies')
    arc.add_argument('--file', action='append', required=True,
                     help='File to archive; repeat per file, unique names, no whole directories')
    verify = sub.add_parser('verify-archive', help='Verify archived copies and task pointers against the '
                                                    'manifest before deleting sources')
    verify.add_argument('directory', help='Archive directory to re-verify')
    comp = sub.add_parser('component', help='Capture declared component use and source hashes')
    comp.add_argument('--name', required=True, help='Component identity, e.g. the skill name tdd')
    comp.add_argument('--mode', required=True, choices=['native', 'read', 'reuse', 'degraded'],
                      help='native host invocation, read of the source, reuse of prior verification, '
                           'or degraded without the skill')
    comp.add_argument('--skill', help='Path to the component source file; required unless degraded')
    comp.add_argument('--file', action='append', default=[],
                      help='Referenced component file to copy alongside the record; repeatable')
    comp.add_argument('--proof', required=True, help='Execution trace/output, not just a source listing')
    comp.add_argument('--adaptation', required=True, help='Identifier of the adaptation applied, e.g. pc-0.3')
    comp.add_argument('--reason', default='', help='Observed missing capability or limit; required for degraded')
    comp.add_argument('--out', required=True,
                      help='New directory outside the repository for component.json and the copies')
    val = sub.add_parser('validate', help='Check supplied evidence records against current tree')
    val.add_argument('record', help='Path to the task.json record to check')
    val.add_argument('--repo', default='.', help='Path to the project repository the record binds')
    if workflow is not None:
        workflow.add_parsers(sub)


def main():
    workflow_commands = {'plan', 'next', 'finish', 'acceptance', 'stage-complete', 'stage-receipt',
                         'receipt-refile', 'stage-resume', 'operation', 'component-event', 'review-input',
                         'dispatch', 'finding-close', 'retrospective', 'merge-gate'}
    workflow = None
    if (sys.argv[1:2] and sys.argv[1] in workflow_commands) or sys.argv[1:] in (['--help'], ['-h']):
        sys.dont_write_bytecode = True
        import workflow
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    add_evidence_parsers(sub, workflow)
    args = parser.parse_args()
    try:
        if args.command in workflow_commands:
            return workflow.dispatch(args)
        if args.command == 'snapshot':
            return snapshot(args.repo, args.base, args.out)
        if args.command == 'run':
            argv = args.argv[1:] if args.argv[:1] == ['--'] else args.argv
            return run_check(args.repo, args.out, argv, require_pipefail=getattr(args, 'version', None) == 2)
        if args.command == 'archive':
            return archive(args.out, args.file)
        if args.command == 'verify-archive':
            return verify_archive(args.directory)
        if args.command == 'component':
            return component(args)
        if args.command == 'validate':
            return validate(args.record, args.repo)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError, StopIteration) as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
