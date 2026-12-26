package tools

// Long descriptions written as one literal per line, as in abgeo/georgia-mcp.
const (
	searchDescription = "Part one. " +
		"Part two. " +
		"Part three. " +
		"Part four. " +
		"Part five. " +
		"Part six. " +
		"Part seven. " +
		"Part eight. " +
		"Part nine. " +
		"Part ten. " +
		"Part eleven. " +
		"Part twelve."
)

func Register(s *Server, region string) {
	s.AddTool(&mcp.Tool{
		Name:        "go_search",
		Description: searchDescription,
	}, nil)
	s.AddTool(mcp.NewTool("go_region",
		mcp.WithDescription("Line one. "+
			"Line two. "+
			"Line three. "+
			"Line four. "+
			"Line five. "+
			"Line six. "+
			region+
			" Line seven. "+
			"Line eight. "+
			"Line nine. "+
			"Line ten. "+
			"Line eleven."),
	), nil)
}
