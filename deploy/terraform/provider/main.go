// The provider manages routing configuration only. Credentials come from the process environment.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strings"
	"time"

	"github.com/hashicorp/terraform-plugin-sdk/v2/diag"
	"github.com/hashicorp/terraform-plugin-sdk/v2/helper/schema"
	"github.com/hashicorp/terraform-plugin-sdk/v2/helper/validation"
	"github.com/hashicorp/terraform-plugin-sdk/v2/plugin"
)

type connection struct{ endpoint, token string }
type fleet struct {
	Name      string  `json:"name"`
	Agent     string  `json:"agent"`
	Model     string  `json:"model"`
	Candidate *string `json:"candidate"`
	Percent   int     `json:"percent"`
	Paused    bool    `json:"paused"`
	Revision  int     `json:"revision"`
}

func provider() *schema.Provider {
	return &schema.Provider{
		Schema: map[string]*schema.Schema{
			"endpoint": {Type: schema.TypeString, Required: true, DefaultFunc: schema.EnvDefaultFunc("RUNBRICKS_URL", nil)},
		},
		ConfigureContextFunc: func(ctx context.Context, d *schema.ResourceData) (interface{}, diag.Diagnostics) {
			base := strings.TrimRight(d.Get("endpoint").(string), "/")
			addr, err := url.Parse(base)
			if err != nil || addr.Host == "" || addr.User != nil || addr.RawQuery != "" || addr.Fragment != "" ||
				(addr.Scheme != "https" && !(addr.Scheme == "http" && (addr.Hostname() == "127.0.0.1" || addr.Hostname() == "localhost" || addr.Hostname() == "::1"))) {
				return nil, diag.Errorf("set a valid HTTPS endpoint or an HTTP localhost URL")
			}
			token := os.Getenv("RUNBRICKS_TOKEN")
			if token == "" {
				return nil, diag.Errorf("set RUNBRICKS_TOKEN")
			}
			return connection{base, token}, nil
		},
		ResourcesMap: map[string]*schema.Resource{
			"runbricks_fleet": {
				CreateContext: save, UpdateContext: save, ReadContext: read, DeleteContext: remove,
				Importer: &schema.ResourceImporter{StateContext: schema.ImportStatePassthroughContext},
				Schema: map[string]*schema.Schema{
					"name":      {Type: schema.TypeString, Required: true, ForceNew: true, ValidateFunc: validation.StringMatch(validName, "invalid fleet name")},
					"agent":     {Type: schema.TypeString, Required: true, ForceNew: true},
					"model":     {Type: schema.TypeString, Required: true},
					"candidate": {Type: schema.TypeString, Optional: true, Default: ""},
					"percent":   {Type: schema.TypeInt, Optional: true, Default: 0, ValidateFunc: validation.IntBetween(0, 100)},
					"paused":    {Type: schema.TypeBool, Optional: true, Default: false},
					"revision":  {Type: schema.TypeInt, Computed: true},
				},
			},
		},
	}
}

var validName = regexp.MustCompile("^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")

func (c connection) call(ctx context.Context, method, name string, data *fleet, rev int) (fleet, int, error) {
	var out fleet
	if !validName.MatchString(name) {
		return out, 0, fmt.Errorf("invalid fleet name")
	}
	path := c.endpoint + "/v1/fleets/" + name
	if method == "DELETE" {
		path += fmt.Sprintf("?expected=%d", rev)
	}
	var body bytes.Buffer
	if data != nil {
		if err := json.NewEncoder(&body).Encode(data); err != nil {
			return out, 0, err
		}
	}
	req, err := http.NewRequestWithContext(ctx, method, path, &body)
	if err != nil {
		return out, 0, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+c.token)
	client := http.Client{Timeout: 20 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	res, err := client.Do(req)
	if err != nil {
		return out, 0, err
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		return out, res.StatusCode, fmt.Errorf("%s fleet %s returned HTTP %d", method, name, res.StatusCode)
	}
	if method != "DELETE" {
		err = json.NewDecoder(res.Body).Decode(&out)
	}
	return out, res.StatusCode, err
}
func apply(d *schema.ResourceData, f fleet) diag.Diagnostics {
	cand := ""
	if f.Candidate != nil {
		cand = *f.Candidate
	}
	d.SetId(f.Name)
	for k, v := range map[string]interface{}{"name": f.Name, "agent": f.Agent, "model": f.Model, "candidate": cand, "percent": f.Percent, "paused": f.Paused, "revision": f.Revision} {
		if err := d.Set(k, v); err != nil {
			return diag.FromErr(err)
		}
	}
	return nil
}
func read(ctx context.Context, d *schema.ResourceData, m interface{}) diag.Diagnostics {
	f, status, err := m.(connection).call(ctx, "GET", d.Id(), nil, 0)
	if status == 404 {
		d.SetId("")
		return nil
	}
	if err != nil {
		return diag.FromErr(err)
	}
	return apply(d, f)
}
func save(ctx context.Context, d *schema.ResourceData, m interface{}) diag.Diagnostics {
	f := fleet{Name: d.Get("name").(string), Agent: d.Get("agent").(string), Model: d.Get("model").(string), Percent: d.Get("percent").(int), Paused: d.Get("paused").(bool)}
	if d.Id() != "" {
		old, _ := d.GetChange("revision")
		f.Revision = old.(int)
	}
	if cand := d.Get("candidate").(string); cand != "" {
		f.Candidate = &cand
	}
	saved, _, err := m.(connection).call(ctx, "PUT", f.Name, &f, 0)
	if err != nil {
		return diag.FromErr(err)
	}
	return apply(d, saved)
}
func remove(ctx context.Context, d *schema.ResourceData, m interface{}) diag.Diagnostics {
	_, status, err := m.(connection).call(ctx, "DELETE", d.Id(), nil, d.Get("revision").(int))
	if err != nil && status != 404 {
		return diag.FromErr(err)
	}
	d.SetId("")
	return nil
}
func main() { plugin.Serve(&plugin.ServeOpts{ProviderFunc: provider}) }
