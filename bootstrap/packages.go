// Native package transport and lockfile handling. Only Fire decides whether
// library declarations are allowed and whether the consumer's proofs hold.
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strings"
	"time"
)

const fireOrigin = "https://firelang.si"
const lockName = "fire.lock"
const unitLimit = 1 << 20 // what the compiler accepts
const packageLimit = 96 << 10
const lockLimit = 1 << 20

var nameRE = regexp.MustCompile(`^[a-z][a-z0-9_]{0,31}$`)
var versionRE = regexp.MustCompile(`^(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})$`)
var textRE = regexp.MustCompile(`^[\t\n -~]+$`)
var jsonMode bool

type library struct {
	Name        string `json:"name"`
	Version     string `json:"version"`
	Description string `json:"description"`
	Example     string `json:"example"`
	Source      string `json:"source"`
	SHA         string `json:"sha256"`
	Origin      string `json:"origin,omitempty"`
}

type lock struct {
	Format    int       `json:"format"`
	Libraries []library `json:"libraries"`
}

func digest(s string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(s))) }
func (p library) id() string { return p.Name + "@" + p.Version }
func (p library) validate() error {
	if !nameRE.MatchString(p.Name) || !versionRE.MatchString(p.Version) {
		return errors.New("expected lowercase name and exact x.y.z version")
	}
	if len(p.Description) > 160 || !regexp.MustCompile(`^[ -~]+$`).MatchString(p.Description) ||
		len(p.Example) > 1024 || !textRE.MatchString(p.Example) || len(p.Source) > 32768 || !textRE.MatchString(p.Source) {
		return errors.New("expected ASCII description, example and source (160, 1024 and 32768 byte limits)")
	}
	if p.SHA != digest(p.Source) {
		return fmt.Errorf("%s: source SHA-256 mismatch", p.id())
	}
	return nil
}

func prove(src string, args ...string) error {
	if len(src) > unitLimit || strings.IndexByte(src, 0) >= 0 {
		return errors.New("invalid or oversized compilation unit")
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	exe := "firec"
	if runtime.GOOS == "windows" {
		exe += ".exe"
	}
	// Only programs get the standard library. Each library still has to
	// pass --package on its own, before it can be part of a program.
	if args[0] == "--check" {
		std, err := os.ReadFile(filepath.Join(filepath.Dir(self), "..", "std", "std.fire"))
		if err != nil {
			return fmt.Errorf("this copy of Fire is incomplete: %w", err)
		}
		src += "\n#std\n" + string(std)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, filepath.Join(filepath.Dir(self), exe), args...)
	cmd.Stdin = strings.NewReader(src)
	if out, err := cmd.CombinedOutput(); err != nil {
		if errors.Is(ctx.Err(), context.DeadlineExceeded) {
			return errors.New("proof check timed out after 30 seconds")
		}
		return fmt.Errorf("proof failed (%w): %s", err, strings.TrimSpace(string(out)))
	}
	return nil
}

func read(r io.Reader, limit int) ([]byte, error) {
	data, err := io.ReadAll(io.LimitReader(r, int64(limit)+1))
	if err != nil {
		return nil, err
	}
	if len(data) > limit {
		return nil, errors.New("file or registry response exceeds size limit")
	}
	return data, nil
}
func local(path string, limit int) ([]byte, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() {
		return nil, fmt.Errorf("not a regular file: %s", path)
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	return read(f, limit)
}
func decode(b []byte, dest any) error {
	d := json.NewDecoder(bytes.NewReader(b))
	d.DisallowUnknownFields()
	if err := d.Decode(dest); err != nil {
		return err
	}
	if d.Decode(new(any)) != io.EOF {
		return errors.New("unexpected trailing data")
	}
	return nil
}
func save(path string, v any, limit int) error {
	var b bytes.Buffer
	enc := json.NewEncoder(&b)
	enc.SetEscapeHTML(false)
	enc.SetIndent("", "  ")
	if err := enc.Encode(v); err != nil {
		return err
	}
	if b.Len() > limit {
		return errors.New("package or lockfile too large")
	}
	tmp, err := os.CreateTemp(".", ".fire-pkg-*")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	_, err = tmp.Write(b.Bytes())
	closeErr := tmp.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	return os.Rename(tmp.Name(), path)
}

// Locks contain the actual source; a fresh worktree never needs the registry.
func loadLock(allowMissing bool) (lock, error) {
	var l lock
	b, err := local(lockName, lockLimit)
	if allowMissing && errors.Is(err, os.ErrNotExist) {
		return lock{Format: 1, Libraries: []library{}}, nil
	}
	if err != nil {
		return l, err
	}
	if err := decode(b, &l); err != nil {
		return l, fmt.Errorf("invalid fire.lock: %w", err)
	}
	if l.Format != 1 || l.Libraries == nil || len(l.Libraries) > 32 {
		return l, errors.New("invalid fire.lock format or library count")
	}
	for i, p := range l.Libraries {
		if err := p.validate(); err != nil {
			return l, err
		}
		if i > 0 && l.Libraries[i-1].Name >= p.Name {
			return l, errors.New("unsorted or duplicate library in fire.lock")
		}
	}
	return l, nil
}

// Editors supply unsaved main source, but must admit exactly the same
// pinned library bytes as a project build. Never execute examples here.
func libraryPrefix(l lock) (string, error) {
	var b strings.Builder
	for _, p := range l.Libraries {
		if err := prove(p.Source, "--package", p.Name); err != nil {
			return "", fmt.Errorf("%s: %w", p.id(), err)
		}
		b.WriteString(p.Source)
		b.WriteString("\n\n")
	}
	return b.String(), nil
}
func compose(l lock) (string, int, error) {
	if _, err := local("fire.toml", 65536); err != nil {
		return "", 0, err
	}
	src, err := local("src/main.fire", unitLimit)
	if err != nil {
		return "", 0, err
	}
	prefix, err := libraryPrefix(l)
	if err != nil {
		return "", 0, err
	}
	if len(prefix)+len(src) > unitLimit {
		return "", 0, errors.New("libraries and main exceed 1 MiB")
	}
	return prefix + string(src), strings.Count(prefix, "\n"), nil
}
func verify(l lock) error {
	src, _, err := compose(l)
	if err != nil {
		return err
	}
	if err := prove(src, "--check"); err != nil {
		return fmt.Errorf("src/main.fire: %w", err)
	}
	tests, err := os.ReadDir("tests")
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	for _, t := range tests {
		if !strings.HasSuffix(t.Name(), ".fire") {
			continue
		}
		path := filepath.Join("tests", t.Name())
		data, err := local(path, unitLimit)
		if err != nil {
			return err
		}
		if err := prove(src+"\n"+string(data), "--check"); err != nil {
			return fmt.Errorf("%s: %w", path, err)
		}
	}
	return nil
}

func registryClient() *http.Client {
	return &http.Client{Timeout: 15 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
}

func registry(query string, dest any, limit int) error {
	origin := strings.TrimSuffix(os.Getenv("FIRE_REGISTRY"), "/")
	if origin == "" {
		origin = fireOrigin
	}
	u, err := url.Parse(origin)
	if err != nil || u.Host == "" || u.User != nil || u.Path != "" || u.RawQuery != "" || u.Fragment != "" || (u.Scheme != "https" && !(u.Scheme == "http" && (u.Hostname() == "localhost" || u.Hostname() == "127.0.0.1" || u.Hostname() == "::1"))) {
		return errors.New("FIRE_REGISTRY must be an HTTPS origin or HTTP loopback")
	}
	res, err := registryClient().Get(origin + "/api/packages" + query)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		return fmt.Errorf("registry returned HTTP %d", res.StatusCode)
	}
	b, err := read(res.Body, limit)
	if err != nil {
		return err
	}
	return decode(b, dest)
}
func search(term string) error {
	var releases []library
	if err := registry("", &releases, 4<<20); err != nil {
		return err
	}
	matches := []library{}
	for _, p := range releases {
		if err := p.validate(); err != nil {
			return err
		}
		if strings.Contains(strings.ToLower(p.id()+" "+p.Description+" "+p.Source+" "+p.Example), strings.ToLower(term)) {
			matches = append(matches, p)
			if !jsonMode {
				fmt.Printf("%s  %s\n  fire add %s --sha256 %s\n", p.id(), p.Description, p.id(), p.SHA)
			}
		}
	}
	if jsonMode {
		return json.NewEncoder(os.Stdout).Encode(matches)
	}
	return nil
}
func report(s string) error {
	if jsonMode {
		return json.NewEncoder(os.Stdout).Encode(map[string]any{"ok": true, "output": s})
	}
	fmt.Println(s)
	return nil
}
func add(spec, pin string, replace bool) error {
	var p library
	if strings.HasSuffix(spec, ".firepkg") {
		data, err := local(spec, packageLimit)
		if err != nil {
			return err
		}
		if err := decode(data, &p); err != nil {
			return err
		}
	} else {
		name, version, _ := strings.Cut(spec, "@")
		if !nameRE.MatchString(name) || !versionRE.MatchString(version) || pin == "" {
			return errors.New("use fire add NAME@VERSION --sha256 HASH (see fire search)")
		}
		if err := registry("?name="+name+"&version="+version, &p, packageLimit); err != nil {
			return err
		}
		if spec != p.id() {
			return errors.New("registry returned another release")
		}
	}
	if err := p.validate(); err != nil {
		return err
	}
	if pin != "" && p.SHA != pin {
		return errors.New("wrong SHA-256 pin")
	}
	p.Origin = "" // The lock records code, not trust claims from a registry.
	guard, err := os.OpenFile(".fire-lock-update", os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return fmt.Errorf("cannot acquire package update lock: %w", err)
	}
	guard.Close()
	defer os.Remove(".fire-lock-update")
	l, err := loadLock(true)
	if err != nil {
		return err
	}
	i := sort.Search(len(l.Libraries), func(i int) bool { return l.Libraries[i].Name >= p.Name })
	if i < len(l.Libraries) && l.Libraries[i].Name == p.Name {
		old := l.Libraries[i]
		if old.Version == p.Version && old.SHA != p.SHA {
			return errors.New("same version, different source; bump the version")
		}
		if old.Version != p.Version && !replace {
			return errors.New("use --replace to change a locked version")
		}
		l.Libraries[i] = p
	} else {
		if len(l.Libraries) >= 32 {
			return errors.New("maximum 32 libraries")
		}
		l.Libraries = append(l.Libraries, p)
		sort.Slice(l.Libraries, func(i, j int) bool { return l.Libraries[i].Name < l.Libraries[j].Name })
	}
	if err := verify(l); err != nil {
		return err
	}
	if err := save(lockName, l, lockLimit); err != nil {
		return err
	}
	return report("locked " + p.id() + " sha256:" + p.SHA + " after project proofs passed")
}

func scaffold(name string) error {
	if !nameRE.MatchString(name) {
		return errors.New("use a lowercase package identifier of 1 to 32 characters")
	}
	if err := os.Mkdir(name, 0755); err != nil {
		return err
	}
	if err := os.Mkdir(filepath.Join(name, "src"), 0755); err != nil {
		return err
	}
	for path, data := range map[string]string{
		"fire.toml":       fmt.Sprintf("[package]\nname = %q\nversion = \"0.1.0\"\nedition = \"2026\"\n", name),
		"src/main.fire":   fmt.Sprintf("def %[1]s.half(x: u64) : u64 := x / 2\n\ntheorem %[1]s.bounded(x: u64) : %[1]s.half(x) <= x := by decide\n", name),
		"description.txt": "Divide a nonnegative integer by two, rounding down.\n",
		"example.fire":    "#eval " + name + ".half(84)\n",
		".gitignore":      "/target/\n*.firepkg\n",
	} {
		if err := os.WriteFile(filepath.Join(name, path), []byte(data), 0644); err != nil {
			return err
		}
	}
	return report("created " + name + "; run fire -C " + name + " pack")
}

func publish(p library, token string) error {
	if origin := os.Getenv("FIRE_REGISTRY"); origin != "" && strings.TrimSuffix(origin, "/") != fireOrigin {
		return errors.New("publishing only supports https://firelang.si; unset FIRE_REGISTRY")
	}
	if len(token) > 1000 || !regexp.MustCompile(`^fire_pub_[a-zA-Z0-9._-]+$`).MatchString(token) {
		return errors.New("set FIRE_PUBLISH_TOKEN from https://firelang.si/packages#publish; do not use a Codegraff key")
	}
	data, err := json.Marshal(p)
	if err != nil || len(data) > packageLimit {
		return errors.New("package exceeds upload limit")
	}
	req, err := http.NewRequest(http.MethodPost, fireOrigin+"/api/packages", bytes.NewReader(data))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+token)
	unknown := errors.New("publication not confirmed; check the registry before retrying")
	res, err := registryClient().Do(req)
	if err != nil {
		return unknown
	}
	defer res.Body.Close()
	switch res.StatusCode {
	case http.StatusCreated:
		var receipt struct {
			OK bool `json:"ok"`
		}
		body, err := read(res.Body, 4096)
		if err != nil || json.Unmarshal(body, &receipt) != nil || !receipt.OK {
			return unknown
		}
		return report("published " + p.id() + " sha256:" + p.SHA)
	case 401:
		return errors.New("invalid, expired or revoked Fire publishing token")
	case 403:
		return errors.New("publishing token does not cover this package")
	case 409:
		return errors.New("package name or version unavailable; published versions are immutable")
	case 422:
		return errors.New("registry rejected package format or digest")
	case 429:
		return errors.New("registry or publisher limit reached")
	default:
		return unknown
	}
}

func pack(mode, token string) error {
	if _, err := os.Lstat(lockName); !errors.Is(err, os.ErrNotExist) {
		return errors.New("packages must be self-contained; fire.lock not allowed")
	}
	manifest, err := local("fire.toml", 65536)
	if err != nil {
		return err
	}
	var p library
	for key, dest := range map[string]*string{"name": &p.Name, "version": &p.Version} {
		lines := regexp.MustCompile(`(?m)^[ \t]*`+key+`[ \t]*=[ \t]*"([^"]+)"[ \t\r]*(?:#.*)?$`).FindAllSubmatch(manifest, -1)
		if len(lines) != 1 {
			return fmt.Errorf("expected one %s in fire.toml", key)
		}
		*dest = string(lines[0][1])
	}
	for path, dest := range map[string]*string{"src/main.fire": &p.Source, "description.txt": &p.Description, "example.fire": &p.Example} {
		data, err := local(path, 65536)
		if err != nil {
			return err
		}
		*dest = strings.ReplaceAll(string(data), "\r\n", "\n")
	}
	p.Description = strings.TrimSpace(p.Description)
	p.SHA = digest(p.Source)
	if err := p.validate(); err != nil {
		return err
	}
	if err := prove(p.Source, "--package", p.Name); err != nil {
		return err
	}
	if err := prove(p.Source+"\n"+p.Example, "--check"); err != nil {
		return fmt.Errorf("example.fire: %w", err)
	}
	if err := verify(lock{}); err != nil {
		return err
	}
	switch mode {
	case "--dry-run":
		return json.NewEncoder(os.Stdout).Encode(p)
	case "--yes":
		return publish(p, token)
	}
	path := p.Name + "-" + p.Version + ".firepkg"
	if err := save(path, p, packageLimit); err != nil {
		return err
	}
	return report("packed " + path + " sha256:" + p.SHA + "; review before uploading to https://firelang.si/packages#publish")
}
func dispatch(a []string, token string) error {
	if len(a) == 0 {
		return errors.New("see fire help pkg")
	}
	switch a[0] {
	case "pkg":
		if len(a) == 3 && a[1] == "init" {
			return scaffold(a[2])
		}
		if len(a) == 2 && a[1] == "verify" {
			l, err := loadLock(false)
			if err != nil {
				return err
			}
			if err := verify(l); err != nil {
				return err
			}
			return report("verified fire.lock and project proofs")
		}
	case "pack":
		if len(a) == 1 {
			return pack("pack", "")
		}
	case "publish":
		if len(a) == 2 && (a[1] == "--dry-run" || a[1] == "--yes") {
			return pack(a[1], token)
		}
		return errors.New("preview public source with publish --dry-run, then use publish --yes to publish it")
	case "search":
		if len(a) <= 2 {
			return search(strings.Join(a[1:], ""))
		}
	case "add":
		if len(a) < 2 {
			break
		}
		spec := a[1]
		a = a[2:]
		pin := ""
		replace := false
		for len(a) > 0 {
			switch {
			case a[0] == "--sha256" && len(a) > 1 && pin == "" && regexp.MustCompile(`^[a-f0-9]{64}$`).MatchString(a[1]):
				pin = a[1]
				a = a[2:]
			case a[0] == "--replace" && !replace:
				replace = true
				a = a[1:]
			default:
				return errors.New("expected --sha256 HEX and/or --replace")
			}
		}
		return add(spec, pin, replace)
	case "editor-prefix":
		if len(a) != 1 {
			break
		}
		l, err := loadLock(false)
		if err != nil {
			return err
		}
		prefix, err := libraryPrefix(l)
		if err != nil {
			return err
		}
		_, err = io.WriteString(os.Stdout, prefix)
		return err
	case "compose":
		if len(a) != 2 {
			break
		}
		l, err := loadLock(false)
		if err != nil {
			return err
		}
		src, prefixLines, err := compose(l)
		if err != nil {
			return err
		}
		f, err := os.OpenFile(a[1], os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
		if err != nil {
			return err
		}
		_, err = f.WriteString(src)
		closeErr := f.Close()
		if err != nil {
			return err
		}
		if closeErr != nil {
			return closeErr
		}
		// The driver maps locations in this exact snapshot back to main.
		_, err = fmt.Fprintln(os.Stdout, prefixLines)
		return err
	}
	return errors.New("invalid package command; see fire help pkg")
}
func main() {
	a := os.Args[1:]
	if len(a) > 0 && a[len(a)-1] == "--json" {
		jsonMode = true
		a = a[:len(a)-1]
	}
	token := os.Getenv("FIRE_PUBLISH_TOKEN")
	if err := os.Unsetenv("FIRE_PUBLISH_TOKEN"); err != nil {
		fmt.Fprintln(os.Stderr, "fire: cannot isolate publishing credential")
		os.Exit(1)
	}
	if err := dispatch(a, token); err != nil {
		if jsonMode {
			json.NewEncoder(os.Stdout).Encode(map[string]any{"ok": false, "diagnostic": err.Error()})
		} else {
			fmt.Fprintln(os.Stderr, "fire:", err)
		}
		os.Exit(1)
	}
}
